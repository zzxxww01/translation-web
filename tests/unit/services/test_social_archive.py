"""Publication evidence and age are independent of translation or copy state."""

import asyncio
import json
import time
from threading import RLock
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from src.services import social_intake as gate
from src.services.review import Desk
from src.services.slack_store import SlackStore

C = "C12345678"
M = "U11111111"
OPS = "U22222222"
DAY = 86400
AT = 1790000000
T = f"{AT}.000001"
RULES = {"publishers": [OPS]}
TITLE = "Why high speed GPU circuit boards need smooth copper foil for signal integrity. A guide to HVLP."


def msg(delta, text, user=OPS):
    return dict(user=user, text=text, ts=f"{AT + delta}.000001", thread_ts=T)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    now = [AT + 41 * DAY]
    monkeypatch.setattr(time, "time", lambda: now[0])
    db = SlackStore(tmp_path / "db")
    raw = [msg(0, TITLE, "A"), msg(1, "posted on socials")]
    db.upsert(C, raw, True)
    inbox = SimpleNamespace(
        auth=lambda: {"user_id": M},
        db=db,
        normalize_message=lambda c, m: dict(m, is_me=False, files=[], user_name="Author", segments=[]),
    )
    ws = SimpleNamespace(data={"projects": {}}, lock=RLock())
    docs = SimpleNamespace(get=lambda _: None, slack_index=lambda: {})
    folder = tmp_path / "review" / "social"
    folder.mkdir(parents=True)
    (folder / "policy.json").write_text(json.dumps({C: RULES}))
    approval = gate.evaluate(raw, M, RULES)
    note = dict(material=approval["material"], action="posted", reason="小红书明细已匹配", through=now[0])

    def configure(entry=None):
        (folder / "retention.json").write_text(json.dumps({C: {"reviewed": {T: entry} if entry else {}}}))

    def restart():
        return Desk(folder.parent, inbox, docs, ws)

    desk = restart()

    def scan(d=desk):
        d.scan({C: "social"}, repost=[C], select_social=True)
        return d.items({C: "social"})

    yield SimpleNamespace(**locals())
    db.close()


def test_known_post_leaves_inbox_without_mutating_editorial_text(setup):
    s = setup
    (row,) = s.scan()
    s.desk._save(s.desk.rows[row["id"]], state="ready", body="手改保留", manual=True)
    s.configure(s.note)
    (hidden,) = s.scan()
    assert hidden["blocked"] and "小红书" in hidden["reason"]
    assert s.desk.rows[hidden["id"]]["body"] == "手改保留"
    assert not s.desk.pending({C})
    assert s.scan(s.restart()) == [hidden]
    s.db.upsert(C, [msg(42 * DAY, "posted again")], False)
    s.now[0] += 2 * DAY
    assert s.scan()[0]["blocked"]
    s.db.upsert(C, [msg(43 * DAY, f"<@{M}> please repost this on WeChat")], False)
    (active,) = s.scan()
    assert active["direct"] and not active["blocked"] and not active["backfill"]
    assert s.desk.rows[active["id"]]["body"] == "手改保留"


def test_prioritized_pick_expires_without_any_new_slack_message(setup):
    s = setup
    s.configure(dict(s.note, action="keep", rank=92, reason="年末适合回顾", until=s.now[0] + DAY))
    (picked,) = s.scan()
    assert picked.get("historyPriority") == 92 and picked["backfill"]
    assert picked["selection"] == "年末适合回顾"
    s.now[0] += DAY
    (hidden,) = s.scan()
    assert hidden["blocked"] and "时效" in hidden["reason"]
    assert not s.desk.pending({C}) and s.scan() == [hidden]


def test_future_history_is_evaluated_before_translation_and_cached_by_material(setup):
    s = setup
    s.configure()
    s.now[0] = AT + DAY * 10
    (current,) = s.scan()
    assert not current["blocked"] and not current["backfill"]
    s.now[0] += DAY * 23
    assert s.scan()[0]["blocked"] and not s.desk.pending({C})
    from src.services import social_archive

    calls = []

    async def judge(prompt):
        calls.append(prompt)
        return {"action": "keep", "rank": 85, "days": 20, "reason": "仍有独立价值"}

    assert asyncio.run(social_archive.poll(s.desk, judge)) == 1
    (ready,) = s.scan()
    assert not ready["blocked"] and ready["historyPriority"] == 85 and ready["backfill"]
    assert s.scan(s.restart()) == [ready]
    assert asyncio.run(social_archive.poll(s.desk, judge)) == 0 and len(calls) == 1
    s.db.upsert(C, [msg(0, TITLE + " Material correction with new content.", "A")], True)
    assert s.scan()[0]["blocked"]
    assert len(s.desk.history_jobs) == 1


def test_archived_material_does_not_reappear_as_fresh_on_edit_or_late_model_reply(setup):
    s = setup
    s.configure(s.note)
    assert not s.scan()
    s.db.upsert(C, [msg(0, TITLE + " Updated copper measurements.", "A")], True)
    assert not s.scan()
    from src.services import social_archive

    async def judge(_):
        s.db.upsert(C, [msg(45 * DAY, "please hold off")], False)
        return {"action": "keep", "rank": 91, "reason": "可读", "days": 20}

    asyncio.run(social_archive.poll(s.desk, judge))
    assert not s.scan()
    assert not s.desk.pending({C})


def test_one_short_lived_benchmark_does_not_wait_a_month_to_expire(setup):
    s = setup
    s.configure()
    s.now[0] = AT + DAY
    (row,) = s.scan()
    d = s.db.social_current(C, T)
    s.db.upsert(C, [msg(2, "thanks")], False)
    ((_, rev),) = s.db.social_changes(
        C, mode=s.db._db.execute("select mode from social_channels where cid=?", (C,)).fetchone()[0]
    )
    assert s.db.social_checked(C, T, rev, dict(d, shelf="news"))
    s.now[0] += DAY * 9
    assert s.scan()[0]["blocked"] and not s.desk.history_jobs


def test_invalid_or_ambiguous_model_receipts_do_not_mark_anything_sent(setup):
    s = setup
    s.configure()
    assert not s.scan()
    from src.services import social_archive

    assert social_archive.validate({"action": "posted", "proof": 3}, [], s.now[0])["action"] != "posted"
    assert (
        social_archive.validate(
            {"action": "keep", "rank": 52, "days": 5, "reason": "质量不足"}, [], s.now[0]
        )["action"]
        != "keep"
    )
    proof = [["小红书", "2026-10-01", "供电网络详解"]]
    answer = dict(action="posted", proof=0, reason="模型虚构的发布记录")
    assert "供电网络详解" in social_archive.validate(answer, proof, s.now[0])["reason"]
    assert social_archive.validate(dict(answer, proof=True), proof, s.now[0])["action"] != "posted"


def test_publication_report_requires_an_actual_publish_time_and_ignores_formulas(tmp_path):
    from src.services import social_reports

    sheet = tmp_path / "report.xlsx"
    with ZipFile(sheet, "w") as f:
        f.writestr(
            "xl/worksheets/sheet1.xml",
            """<worksheet><sheetData>
        <row><c r="A1" t="inlineStr"><is><t>笔记标题</t></is></c><c r="B1" t="inlineStr"><is><t>首次发布时间</t></is></c></row>
        <row><c r="A2" t="inlineStr"><is><t>已发技术分析</t></is></c><c r="B2"><v>2025年03月04日10时12分11秒</v></c></row>
        <row><c r="A3"><v>草稿</v></c><c r="B3"><v>排期</v></c></row>
        <row><c r="A4"><f>URL()</f><v>不可信</v></c><c r="B4"><v>2025年03月05日10时00分00秒</v></c></row>
        </sheetData></worksheet>""",
        )
    assert social_reports.notes(sheet) == [["小红书", "2025-03-04", "已发技术分析"]]


def test_new_export_with_old_dates_invalidates_only_the_still_open_pick(setup):
    from src.services import social_archive

    s = setup
    s.configure(
        dict(
            s.note,
            action="keep",
            rank=95,
            reason="值得回看",
            until=s.now[0] + DAY,
            baseline=gate.digest([]),
        )
    )
    assert s.scan()[0]["historyPriority"] == 95
    report = ["小红书", "2026-10-02", "铜箔与高速电路设计"]
    (s.folder / "reports.json").write_text(
        json.dumps({"sources": {"owner": {"cid": C, "rows": [report]}}})
    )
    assert s.scan()[0]["blocked"]

    async def match(prompt):
        assert "铜箔与高速电路设计" in prompt
        return dict(action="posted", proof=0)

    assert asyncio.run(social_archive.poll(s.desk, match)) == 1
    (row,) = s.scan()
    assert row["blocked"] and "铜箔与高速电路设计" in row["reason"]
    assert not s.desk.pending({C}) and not s.desk.history_jobs


def test_import_scope_is_owner_only_with_a_real_wechat_read_count(setup):
    from src.services import social_reports

    s = setup
    policy = {C: dict(reports=[C], since=1)}
    (s.folder / "retention.json").write_text(json.dumps(policy))
    report = "*WeChat* • *Top Content:* AI in audio • *Performance:* 1,481 reads | 20 shares"
    s.db.upsert(
        C,
        [
            msg(3, report, "other"),
            msg(4, report.replace("1,481 reads", "next week"), M),
            msg(5, report, M),
        ],
        False,
    )
    assert not social_reports.refresh(s.inbox, s.folder, {}, M)
    assert social_reports.refresh(s.inbox, s.folder, {C}, M)
    assert not social_reports.ledger(s.folder, {})
    assert social_reports.ledger(s.folder, {C}) == [
        ("公众号月报", social_reports.day(AT + 5), "AI in audio")
    ]
    assert not social_reports.refresh(s.inbox, s.folder, {C}, M)
    s.now[0] += 700
    assert not social_reports.refresh(s.inbox, s.folder, {C}, M)
    assert not social_reports.wechat("WeChat: Top Content: design • planned for next month", AT)


def test_a_recent_first_release_of_a_scheduled_story_has_its_full_window(setup):
    s = setup
    s.configure()
    s.db.upsert(C, [msg(1, "scheduled for next week"), msg(40 * DAY, "posted on socials")], False)
    s.scan()
    detail = s.db.social_current(C, T)
    assert detail.get("firstRelease") is not None
    assert detail["firstRelease"] == float(msg(40 * DAY, "")["ts"])
    s.db.upsert(C, [msg(41 * DAY, "posted again")], False)
    s.scan()
    assert s.db.social_current(C, T)["firstRelease"] == detail["firstRelease"]
