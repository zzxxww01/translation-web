import io
from types import SimpleNamespace as NS

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageSequence
import pytest

from src.api.routers import wechat_articles as wa
from src.core.project_export_service import ExportBlockedError
from src.services import semianalysis, wechat_editions as ed, wechat_images as wi


def raster(color="red"):
    b = io.BytesIO()
    Image.new("RGB", (30, 20), color).save(b, "PNG")
    return b.getvalue()


def test_still_and_animation_validation(monkeypatch):
    assert wi.normalize(raster())[1] == "png"
    with pytest.raises((OSError, ValueError)):
        wi.normalize(b"<html>sign in</html>")
    b = io.BytesIO()
    a = Image.new("RGB", (100, 100), "red")
    a.save(b, "GIF", save_all=True, append_images=[Image.new("RGB", a.size, "blue")],
           duration=[250, 80], loop=2)
    raw = b.getvalue()
    assert wi.normalize(raw) == (raw, "gif")
    assert wi.NAME.fullmatch("f" * 64 + ".gif")
    assert not wi.NAME.fullmatch("../" + "f" * 64 + ".gif")
    with pytest.raises(ValueError):
        wi._source(None, "demo", "file:///etc/passwd")
    with pytest.raises(ValueError):
        wi._source(None, "demo", "data:image/svg+xml;base64,QQ==")
    # Force the compression path with noisy frames.
    block = io.BytesIO()
    noisy = [Image.effect_noise((120, 120), 40).convert("RGB") for _ in range(3)]
    noisy[0].save(block, "GIF", save_all=True, append_images=noisy[1:], duration=[250, 90, 190], loop=0)
    monkeypatch.setattr(wi, "MAX_GIF", len(block.getvalue()) * .7)
    data, kind = wi.normalize(block.getvalue())
    with Image.open(io.BytesIO(data)) as image:
        assert kind == "gif" and image.info["loop"] == 0
        assert [f.info["duration"] for f in ImageSequence.Iterator(image)] == [250, 90, 190]


def test_incomplete_figures_resume_without_redownloading_or_issuing_tokens(tmp_path, monkeypatch):
    requests = []
    def fetch(url, **kwargs):
        requests.append(url)
        if url.endswith("bad") and requests.count(url) == 1:
            raise TimeoutError()
        return raster("blue" if url.endswith("bad") else "green"), {}
    monkeypatch.setattr(wi, "fetch_public_bytes", fetch)
    source = "# 稿件\n\n## 小节\n\n![](https://ex.com/ok) ![](https://ex.com/bad) ![](https://ex.com/ok)"
    ed.prepare(tmp_path, None, "p", "a", lambda: source)
    task = ed.lookup(tmp_path, "a")
    assert task["state"] == "retry" and task["processed"] == 2 and "html" not in task
    monkeypatch.setattr(ed.time, "time", lambda: task["after"] + 5)
    ed.prepare(tmp_path, None, "p", "a", lambda: source)
    ed.prepare(tmp_path, None, "p", "a", lambda: pytest.fail("should be cached"))
    assert requests.count("https://ex.com/ok") == 1
    ready = ed.lookup(tmp_path, "a")
    assert ready["state"] == "ready" and ready["total"] == 3
    assert len(set(ready["images"])) == 2 and ready["html"].count("<img ") == 3
    assert "ex.com" not in ready["html"]
    assert not (tmp_path / "grants").exists()
    token = wi.grant(tmp_path, ready["images"][:1])
    assert wi.redeem(tmp_path, token, ready["images"][0]).exists()
    for name in ("../anything", ready["images"][1]):
        with pytest.raises(FileNotFoundError):
            wi.redeem(tmp_path, token, name)
    monkeypatch.setattr(ed.time, "time", lambda: task["after"] + wi.LIFETIME + 10)
    with pytest.raises(FileNotFoundError):
        wi.redeem(tmp_path, token, ready["images"][0])


def test_layout_safety_and_export_block(tmp_path):
    text = """# 标题

<img src="https://example.org/img" onerror="no()" srcset="something" style="background:url(x)">

<video poster="hidden"></video><script>bad</script><a href="file:///bad">文本</a>
"""
    html = str(ed.layout(text))
    assert "文本" in html and "标题" in html
    assert all(word not in html for word in ("script", "onerror", "srcset", "url(", "file://", "video"))
    def blocked():
        raise ExportBlockedError("blocked")
    ed.prepare(tmp_path, None, "p", "a", blocked)
    assert ed.lookup(tmp_path, "a")["state"] == "blocked"


def test_review_grants_only_current_copy_and_handles_done(monkeypatch, tmp_path):
    q = semianalysis.Queue(tmp_path / "queue.json")
    q.request("test", "https://newsletter.semianalysis.com/p/test")
    q.update("test", project="p")
    q.finish("test", "# 中文稿\n\n![示例](https://ex.com/p.png)", "v", 2)
    pm = NS(list_summaries=lambda **kwargs: [], _project_dir=lambda pid: tmp_path / pid)
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wi, "fetch_public_bytes", lambda *a, **kw: (raster(), {}))
    wa.prepare_all()
    entry, = q.present([])
    params = dict(key=entry["id"], output=entry["production"][0]["key"])
    app = FastAPI()
    app.include_router(wa.router)
    client = TestClient(app)
    url = "/api/wechat/articles/p"
    assert "html" not in client.get(url, params=params).json()
    result = client.get(url, params=dict(params, full="true")).json()
    assert result["state"] == "ready" and "中文稿" in result["html"]
    assert not (wa.root() / "grants").exists()
    src = result["html"].split('src="')[1].split('"')[0]
    assert client.get(src).headers["content-type"] == "image/png"
    assert client.post(url + "/copy", params=params, json=dict(version="0"*32)).status_code == 409
    version = dict(version=result["version"])
    grant = client.post(url + "/copy", params=params, json=version).json()
    headers = {"X-WX-File": src.split("/")[-1], "X-WX-Ticket": grant["ticket"]}
    assert client.get("/internal/wechat-figure").status_code == 404
    assert client.get("/internal/wechat-figure", headers=headers).content == client.get(src).content
    assert client.head("/internal/wechat-figure", headers=headers).status_code == 200
    assert client.post("/internal/wechat-figure", headers=headers).status_code == 405
    q.mark(entry["id"], entry["version"], True)
    assert client.post(url + "/copy", params=params, json=version).status_code == 409
    assert not q.items()["test"].get("sent")


def test_new_manual_and_slack_primary_rebuild_after_edits(tmp_path, monkeypatch):
    (tmp_path / "meta.json").write_text("{}")
    section = tmp_path / "sections" / "1"
    section.mkdir(parents=True)
    data = section / "meta.json"
    data.write_text("one")
    q = semianalysis.Queue(tmp_path / "jobs.json")
    visible = NS(id="p", primary_target="v", variant_of=None)
    variant = NS(id="v", primary_target=None, variant_of="p")
    pm = NS(list_summaries=lambda **kwargs: [visible, variant], _project_dir=lambda pid: tmp_path,
            get_translation_summary=lambda pid: NS(total_paragraphs=3, translated_paragraphs=3),
            project_export_service=NS(export_markdown=lambda pid, preview_only: data.read_text()))
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wa.article_sent, "read", lambda *args: None)
    wa.prepare_all()
    first = wa._current("v", "", "")
    assert first["state"] == "ready"
    data.write_text("two revised")
    assert wa._current("v", "", "")["state"] == "pending"
    wa.prepare_all()
    assert wa._current("v", "", "")["version"] != first["version"]
    monkeypatch.setattr(wa.review, "_current", lambda: (None, {}))
    monkeypatch.setattr(wa.review_preparation, "resolve", lambda *a: (NS(kind="article"), dict(project="v")))
    assert wa._current("v", "review", "key")["state"] == "ready"
