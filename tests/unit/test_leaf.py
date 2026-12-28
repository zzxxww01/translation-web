"""PRD v1.3 regression fixtures use no Slack or model credentials."""

import shutil
import subprocess
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from src.services import leaf_media as media
from src.services import leaf_sources as sources
from src.services.leaf import Request, Workspace, status, slack_media_runs

C = "C12345678"
T = "1797129376.007669"
MB = 1024**2


def message(ts=T, text="podcast", files=None, links=None):
    return dict(
        ts=ts,
        text=text,
        files=files or [],
        user_name="editor",
        permalink="https://slack.com/x",
        segments=[dict(type="link", url=u, text=u) for u in links or []],
    )


def attachment(i, kind="video", name="same.mp4"):
    return dict(id=f"F0000000{i}", mimetype=kind + "/mp4", name=name, size=100, version="v1")


class Inbox:
    def __init__(self):
        self.messages = [
            message(
                files=[attachment(i) for i in range(6)],
                links=["https://youtu.be/abcdefg", "https://open.spotify.com/episode/abcdefg"],
            )
        ]

    def replies(self, c, t):
        assert (c, t) == (C, T)
        return {"messages": self.messages}


class Agent:
    def __init__(self):
        self.calls = []
        self.result = {"status": "running"}

    def _json(self, method, path, **kw):
        self.calls.append((path, parse_qs(kw.get("data", b"").decode())))
        return {"id": "20261219-120000-abc123"}

    def run(self, rid):
        return self.result

    def files(self, rid):
        return []


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path / "leaf", Inbox(), Agent(), tmp_path / "runs")


def add(ws, **kw):
    return ws.request(Request(**dict(dict(op="collect", channel=C, thread=T, target="F00000000"), **kw)))


def test_automatic_subtitles_continue_the_same_preview_once(ws):
    made = add(ws, op="start", action="subtitle", target="https://youtu.be/abcdefg", auto_prepare=True)
    ws.tick()
    p = ws.data["projects"][made["project"]]
    j = p["jobs"][0]
    assert j["auto_prepare"] and "不等待中间试稿" in ws.client.calls[0][1]["message"][0]
    ws.client.result = dict(status="idle", awaiting_reply=True, source="leaf:" + j["id"], updated_at=1)
    ws.tick()
    assert j["state"] == "tracking"
    ws.tick()
    assert len(ws.client.calls) == 2 and ws.client.calls[1][0].endswith("/messages")
    p["hold"] = "paused"
    ws.client.result["updated_at"] = 2
    ws.tick()
    assert len(ws.client.calls) == 2


def test_sources_and_scope(ws):
    s = ws.sources["slack"]
    s.inbox.messages.append(message("1797129377.1", files=[attachment(1)]))
    assert len(s.list(C, T)[0]) == 8
    s.inbox.messages.append(message("1797129378.1", links=["https://drive.google.com/file/x"]))
    assert s.list(C, T)[0][-1]["kind"] == "external"
    for target in ["https://drive.google.com/file/x", "F00000888", "https://youtu.be/xxxxxx"]:
        with pytest.raises(ValueError):
            add(ws, target=target)
    first = add(ws)
    assert add(ws) == first
    assert not ws.data["projects"][first["project"]]["jobs"]
    s.inbox.messages[0]["files"][0]["version"] = "v2"
    assert add(ws) != first


class Stream:
    def __init__(self, count, fail=False):
        self.count = count
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_bytes(self, n):
        assert n == MB
        chunk = b"a" * n
        for i in range(self.count):
            if self.fail and i == 7:
                raise httpx.ReadError("interrupted")
            yield chunk

    def stream(self, method, url, headers, follow_redirects):
        assert follow_redirects is False
        self.start = int(headers.get("Range", "bytes=0-")[6:-1])
        self.status_code = 206 if self.start else 200
        self.headers = {"content-range": f"bytes {self.start}-{self.count * MB - 1}/{self.count * MB}"}
        self.count -= self.start // MB
        return self


def test_resume(tmp_path, monkeypatch):
    stream = Stream(12, True)
    client = SimpleNamespace(_headers={}, _http=stream)
    path = tmp_path / "source.mp4"
    progress = []

    def get(size=12 * MB, url="https://files.slack.com/test"):
        sources.transfer(client, url, path, size, progress.append)

    with pytest.raises(ValueError, match="中断"):
        get()
    stream.fail = False
    get()
    assert stream.start == 7 * MB and path.stat().st_size == 12 * MB and list(tmp_path.iterdir()) == [path]
    assert progress == list(range(MB, 13 * MB, MB))
    with pytest.raises(ValueError, match="上限"):
        get(1024**3 + 1)
    with pytest.raises(ValueError, match="Slack"):
        get(url="https://external.test/")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(ValueError, match="空间"):
        get()


@pytest.mark.parametrize("action", ["subtitle", "podcast", "transcript", "short"])
def test_once_and_reconcile(ws, action, monkeypatch):
    def fake(self, item, dest, progress):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"media")

    monkeypatch.setattr(sources.SlackSource, "fetch", fake)
    monkeypatch.setattr(media, "probe", lambda p: dict(duration=10, width=640, audio=True))
    monkeypatch.setattr(media, "waveform", lambda *args: [1, 2])
    launch = lambda: add(ws, op="start", action=action)
    result = launch()
    assert result == launch()
    ws.tick()
    assert ws.client.calls[0][1]["harness"] == ["codex"]
    p = ws.data["projects"][result["project"]]
    assert ws.data["assets"][p["primary"]]["audio"]
    with monkeypatch.context() as patch:
        patch.setattr(slack_media_runs, "add_run", lambda *args, **kw: (_ for _ in ()).throw(OSError()))
        ws.tick()
    assert launch() == result
    ws.tick()
    assert len(slack_media_runs.list_runs(ws.root.parent / "media_runs.json", C, T)) == 1
    assert len(ws.client.calls) == 1
    ws.client.result = dict(status="idle", result_ok=True)
    ws.tick()
    assert p["jobs"][0]["state"] == "failed" and "leaf.json" in p["jobs"][0]["error"]
    ws.request(Request(op="retry", **result))
    ws.tick()
    assert ws.client.calls[-1][0].endswith("/messages")
    assert len(ws.client.calls) == 2


def test_result_contract():
    assert status(dict(status="idle")) == "failed"
    assert status(dict(status="idle", result_ok=False)) == "failed"
    assert status(dict(status="idle", result_ok=True, busy=True)) == "tracking"
    assert status(dict(status="idle", awaiting_reply=True)) == "waiting"
    assert status(dict(status="error", error="任务已停止")) == "cancelled"
    assert status(dict(status="idle", result_ok=True)) == "verify"


def test_pause_and_publication(ws):
    pid = add(ws, target="")["project"]
    change = lambda op, **kw: ws.request(Request(op=op, project=pid, **kw))
    change("publish", platform="小红书", version="v1")
    messages = ws.sources["slack"].inbox.messages
    messages.extend([message("1797129398.1", "先别发"), message("1797129399.1", "下周发")])
    ws.sync()
    p = ws.data["projects"][pid]
    assert p["hold"]["author"] == "editor" and p["correction"] and p["attention"]["flag"] == "待确认时间"
    with pytest.raises(ValueError, match="暂停"):
        change("publish")
    messages.append(message("1797129400.1", "ok"))
    ws.sync()
    assert p["hold"] and list(p["publications"]) == ["小红书"]
    change("resume", reviewed=True, body="编辑已核对")
    ws.sync()
    assert not p["hold"]
    change("undo", platform="小红书")
    assert p["publications"] == {}
    change("publish", platform="小红书", version="v2")
    assert sources.notice(message(text="2026-12-20 08:00 UTC")).endswith("16:00")


def test_editor_versions_retry_and_staleness(ws, monkeypatch):
    pid = add(ws)["project"]
    p = ws.data["projects"][pid]
    a = ws.data["assets"][p["primary"]]
    a.update(duration=765, width=640, audio=True, state="ready")
    rows = [dict(start=0, end=3, zh="iPhone 18 Pro Max"), dict(start=720, end=765, zh="16 台")]

    def change(op, **kw):
        return ws.request(Request(op=op, project=pid, rev=p["rev"], **kw))

    change("save", rows=rows)
    for x, y in [(0, 765), (0, 3), (720, 765)]:
        change("render", start=x, end=y)
    with monkeypatch.context() as patch:
        patch.setattr(media, "render", lambda *args: (_ for _ in ()).throw(ValueError("模拟中断")))
        ws.tick()
    assert all(j["state"] == "failed" for j in p["jobs"])
    restored = Workspace(ws.root, Inbox(), Agent())
    p = restored.data["projects"][pid]
    for j in p["jobs"]:
        restored.request(Request(op="retry", project=pid, job=j["id"]))
    restored.tick()
    assert all(j["state"] == "done" for j in p["jobs"])
    assert not restored.client.calls
    rows[1]["zh"] = "16 台服务器"
    restored.request(Request(op="save", project=pid, rev=p["rev"], rows=rows))
    assert [j.get("stale", False) for j in p["jobs"]] == [True, False, True]
    assert p["history"][0]["rows"][1]["zh"] == "16 台"
    assert media.display(rows[0]) == rows[0]["zh"]
    with pytest.raises(ValueError):
        media.display(dict(rows[1], screen="116 台"))
    with pytest.raises(ValueError):
        media.display(dict(rows[1], zh="长" * 50))
    with pytest.raises(ValueError):
        media.check(rows, 764)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="local ffmpeg")
def test_real_clip(tmp_path):
    source = tmp_path / "input.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=navy:s=160x90:r=2:d=766",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "ultrafast",
            str(source),
        ],
        check=True,
    )
    opts = dict(kind="video", offset=0, start=720, end=765, title="测试", body="内容", font=16, margin=18)
    rows = [dict(start=720, end=723, zh="iPhone 18 Pro Max"), dict(start=760, end=765, zh="16 台服务器")]
    names = media.render(tmp_path / "clip", source, rows, opts)
    assert "字幕.mp4" in names
    assert media.probe(tmp_path / "clip/字幕.mp4")["duration"] == 45
    text = (tmp_path / "clip/中文.srt").read_text()
    assert "00:00:00,000" in text and "00:00:45,000" in text
    assert not media.probe(source)["audio"]


def test_links_keep_corrections_and_flag_mismatched_audio(ws, monkeypatch):
    import random

    inbox = ws.sources["slack"].inbox
    inbox.messages[0]["files"] = [
        attachment(0, "audio", "episode.wav"),
        attachment(1, name="episode.mp4"),
        attachment(2, "audio", "episode.wav"),
        attachment(3, "text", "episode.srt"),
    ]

    def fake(self, item, dest, progress):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(item["file_id"])

    monkeypatch.setattr(sources.SlackSource, "fetch", fake)
    monkeypatch.setattr(
        media,
        "probe",
        lambda p: dict(
            duration=20 if p.suffix == ".mp4" else 18, width=640 if p.suffix == ".mp4" else 0, audio=True
        ),
    )
    monkeypatch.setattr(media, "waveform", lambda *args: [1, 2])
    rand = random.Random(12)
    x = [rand.randint(0, 500) for i in range(900)]
    waves = {"F00000000": x, "F00000001": [0] * 100 + x, "F00000002": list(reversed(x))}
    monkeypatch.setattr(
        media, "envelope", lambda path, t, d: waves[path.read_text()][round(t * 50) : round((t + d) * 50)]
    )
    pid = add(ws)["project"]
    p = ws.data["projects"][pid]
    ws.request(Request(op="fetch", project=pid))
    ws.tick()
    ws.request(Request(op="save", project=pid, rows=[dict(start=4, end=6, zh="校对后 16 台服务器")]))
    for n in range(1, 4):
        add(ws, project=pid, target=f"F0000000{n}", op="link")
        ws.tick()
    assert p["alignment"][p["assets"][1]]["offset"] == 2
    video = ws.asset_path(ws.data["assets"][p["assets"][1]])
    audio = ws.asset_path(ws.data["assets"][p["clock"]])
    assert media.align(video, audio, 20, 18)["offset"] == -2
    assert p["alignment"][p["assets"][2]]["offset"] is None
    assert p["rows"][0]["zh"] == "校对后 16 台服务器"
    assert all(j["state"] == "done" for j in p["jobs"])
    with pytest.raises(ValueError, match="校时"):
        ws.request(Request(project=pid, op="render", asset=p["assets"][2], start=0, end=15, rev=1))
    result = ws.request(
        Request(project=pid, op="start", asset=p["assets"][1], action="subtitle", harness="antigravity")
    )
    ws.tick()
    assert ws.client.calls[0][1]["harness"] == ["antigravity"]
    ws.request(Request(op="cancel", **result))
    ws.tick()
    assert p["jobs"][-1]["state"] == "cancelled"


def test_subtitle_exports_final_cues_instead_of_raw_recognition(ws, monkeypatch):
    import json

    made = add(ws, op="start", action="subtitle", target="https://youtu.be/abcdefg", auto_prepare=True)
    ws.tick()
    p = ws.data["projects"][made["project"]]
    a = ws.data["assets"][p["primary"]]
    a.update(duration=18, audio=True, state="ready")
    j = p["jobs"][0]
    folder = ws.runs / j["run_id"]
    files = {
        "subs/test.zh.raw.srt": "1\n00:00:00,000 --> 00:00:02,000\n初稿\n",
        "leaf.json": json.dumps([dict(start=1, end=3, speaker="A", en="Hello", zh="你好")]),
        "final_videos/video.mp4": "video",
    }
    for name, body in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf8")
    monkeypatch.setattr(ws.client, "files", lambda _: [dict(path=k, size=len(v)) for k, v in files.items()])
    monkeypatch.setattr(media, "decode", lambda *args: a)
    ws.collect_outputs(p, a, j, False)
    srt = (ws.root / "exports" / j["id"] / "中文.srt").read_text(encoding="utf8")
    assert "00:00:01,000 --> 00:00:03,000\n你好" in srt


def test_import_bilingual_script_and_sample_without_overwriting(ws, monkeypatch):
    import json

    result = add(ws, op="start", action="transcript")
    p = ws.data["projects"][result["project"]]
    a = ws.data["assets"][p["primary"]]
    a.update(duration=18, audio=True, state="ready")
    path = ws.asset_path(a)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"audio")
    ws.tick()
    j = p["jobs"][0]
    folder = ws.runs / j["run_id"]
    folder.mkdir(parents=True)
    script = folder / "leaf.json"
    script.write_text(
        json.dumps([{"start": 1, "end": 3, "speaker": "B", "en": "16 servers", "zh": "16 台服务器"}])
    )
    monkeypatch.setattr(ws.client, "files", lambda _: [dict(path=script.name, size=script.stat().st_size)])
    ws.client.result = {"status": "idle", "awaiting_reply": True}
    ws.tick()
    assert j["state"] == "waiting" and p["rev"] == 1 and p["rows"][0]["speaker"] == "B"
    ws.request(Request(project=p["id"], op="save", rev=1, rows=[dict(p["rows"][0], zh="一共 16 台服务器")]))
    ws.client.result = {"status": "idle", "result_ok": True}
    ws.tick()
    assert j["state"] == "done" and j["stale"] and "中英稿.txt" in j["files"]
    assert "中文.srt" in j["files"]
    srt = (ws.root / "exports" / j["id"] / "中文.srt").read_text(encoding="utf8")
    assert "00:00:01,000 --> 00:00:03,000" in srt and "一共 16 台服务器" in srt
    assert p["rows"][0]["zh"] == "一共 16 台服务器"
    assert "rows" not in ws.snapshot()["projects"][p["id"]]["history"][0]


def test_silent_video_and_cached_pause(ws, monkeypatch):
    source = ws.sources["slack"]
    inbox = source.inbox
    inbox.db = SimpleNamespace(thread=lambda *args: [message(), message("1797129388.2", "hold off on posting")])
    inbox._require_conversation = lambda c: None
    inbox.normalize_message = lambda c, m: m
    ws.watch_drafts([dict(title="old", slack=dict(channel_id=C, thread_ts=T), sent=True)])
    assert next(iter(ws.data["projects"].values()))["correction"]
    result = add(ws, op="start", action="podcast")
    p = ws.data["projects"][result["project"]]
    a = ws.data["assets"][p["primary"]]
    path = ws.asset_path(a)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"video")
    monkeypatch.setattr(media, "probe", lambda path: dict(duration=18, width=640, audio=False))
    ws.tick()
    assert p["jobs"][0]["state"] == "failed" and "未识别到人声" in p["jobs"][0]["error"]
    assert not ws.client.calls


def test_picker_keeps_reposts_and_scripts_without_polluting_media_list(ws):
    inbox = ws.sources["slack"].inbox
    inbox.conversations = lambda: [dict(id=C, name="team", kind="channel")]
    inbox.normalize_message = lambda c, m: m
    inbox.db = SimpleNamespace(messages_in=lambda *args, **kw: [
        dict(channel_id=C, thread_ts=t, **message(ts=t, files=[attachment(1),
             dict(id="F123", version="1", name="show.srt", mimetype="text/plain")]))
        for t in (T, "1797129377.100001")
    ])
    incoming = ws.sources["slack"].incoming
    assert len(incoming()) == 1
    assert [i["kind"] for i in incoming(picker=True)] == ["video", "script"] * 2
    assert len({i["thread"] for i in incoming(picker=True)}) == 2


def test_delivery_ledger_is_versioned_and_does_not_publish(ws):
    from src.services.leaf_delivery import Handoff, transition
    pid = add(ws)["project"]
    p = ws.data["projects"][pid]
    p["jobs"].append(dict(id="job1", state="done", files=["talk.mp3"], asset=p["primary"]))
    def change(action, seq, note=""):
        return transition(ws, Handoff(kind="job", item="job1", project=pid, version="job1",
                                      action=action, note=note, seq=seq), None, None)
    with pytest.raises(ValueError, match="当前状态"):
        change("deliver", 0)
    with pytest.raises(ValueError, match="退回原因"):
        change("return", 0)
    assert change("return", 0, "章节缺失")["stage"] == "returned"
    assert change("submit", 1)["stage"] == "review"
    with pytest.raises(ValueError, match="审核记录"):
        change("approve", 1)
    p["hold"] = {"flag": "暂停发布"}
    with pytest.raises(ValueError, match="原帖"):
        change("approve", 2)
    p["hold"] = None
    assert change("approve", 2)["stage"] == "ready"
    assert change("deliver", 3, "已交编辑")["stage"] == "delivered"
    assert not p["publications"] and not ws.client.calls
    assert len(Workspace(ws.root, Inbox(), Agent()).snapshot()["deliveries"]["job:job1"]["events"]) == 4
    assert change("reopen", 4)["stage"] == "review"
    p["jobs"][0]["stale"] = True
    with pytest.raises(ValueError, match="成品"):
        change("approve", 5)


def test_delivery_changed_text_and_external_records(ws, tmp_path):
    from src.services.leaf_delivery import Handoff, transition, article_version
    pid = add(ws, target="")["project"]
    p = ws.data["projects"][pid]
    p["body"] = "成稿"
    v = ws.snapshot()["projects"][pid]["delivery_version"]
    root = tmp_path / "article"
    root.mkdir()
    (root / "meta.json").write_text("{}")
    pm = SimpleNamespace(_project_dir=lambda _: root)
    draft = {"rev": 2, "state": {"versions": [{"content": "译文"}]}}
    def change(kind, version, action="submit", seq=0):
        req = Handoff(kind=kind, item=pid, action=action, seq=seq, version=version)
        return transition(ws, req, pm, SimpleNamespace(get=lambda _: draft))
    change("project", v)
    p["body"] = "改稿"
    with pytest.raises(ValueError, match="内容已更新"):
        change("project", v, "approve", 1)
    change("post", "2")
    draft["rev"] = 3
    with pytest.raises(ValueError, match="内容已更新"):
        change("post", "2", "approve", 1)
    assert change("post", "3", seq=1)["stage"] == "review"
    v = article_version(root)
    change("article", v)
    section = root / "sections" / "1"
    section.mkdir(parents=True)
    (section / "translation.md").write_text("改稿")
    with pytest.raises(ValueError, match="内容已更新"):
        change("article", v, "approve", 1)
