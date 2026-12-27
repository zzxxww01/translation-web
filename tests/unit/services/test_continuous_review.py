"""Exercise continuous curation on real SlackStore rows without outbound calls."""

import asyncio
import time
from threading import RLock
from types import SimpleNamespace

import pytest

from src.core.file_utils import write_json_atomic
from src.services import social_archive as archive, social_evidence as evidence, social_feed as feed
from src.services.review import Desk
from src.services.slack_store import SlackStore

C, R, ME, OPS = "C12345678", "C22345678", "U11111111", "U22222222"
NOW = 1798300000
DAY = 86400
TEXT = "AgentX results for Jalapeno inference show 17x higher performance per watt than Rubin on the GPU benchmark."
ZH = "Jalapeno 推理实测每瓦性能达到 Rubin 的 17 倍，详细对比加速器在不同负载下的能效表现。"


def ts(n):
    return f"{NOW + n}.123456"


def msg(i, text, user=OPS, root=0, **kw):
    return dict(ts=ts(i), thread_ts=ts(root), text=text, user=user, **kw)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    now = [NOW + 60]
    monkeypatch.setattr(time, "time", lambda: now[0])
    db = SlackStore(tmp_path / "mirror.db")
    inbox = SimpleNamespace(
        db=db,
        auth=lambda: {"user_id": ME},
        normalize_message=lambda c, m: dict(
            m, user_name="Author", is_me=False, segments=[], files=m.get("files", [])
        ),
    )
    path = tmp_path / "review"
    folder = path / "social"
    folder.mkdir(parents=True)
    write_json_atomic(folder / "policy.json", {C: dict(publishers=[OPS])})
    write_json_atomic(folder / "retention.json", {C: dict(reports=[R], since=NOW - 60 * DAY, reviewed={})})
    allowed = {C: "social", R: "team"}

    def make():
        return Desk(
            path,
            inbox,
            SimpleNamespace(get=lambda _: None, slack_index=lambda: {}),
            SimpleNamespace(lock=RLock(), data={"projects": {}}),
        )

    d = make()

    def scan(obj=d):
        obj.scan(allowed, repost=[C], select_social=True)
        return [r for r in obj.items(allowed) if not r["blocked"]]

    def insert(*rows, channel=C):
        db.upsert(channel, list(rows), True)

    insert(msg(0, TEXT, "AUTHOR"), msg(1, "posted on socials"))
    calls = []

    def decide(action="keep", **extra):
        async def model(prompt):
            calls.append(prompt)
            return {"action": action, "reason": "能效的变化值得关注", "rank": 89, "days": 4, **extra}

        return asyncio.run(archive.poll(d, model))

    yield SimpleNamespace(**locals())
    db.close()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("【芯片提速两倍？ - 小红书】 <https://xhslink.com/a/test?app=1>", True),
        ("I have posted in Wechat:party_blob:", True),
        ("Posted on socials. <@U11111111> for XHS", False),
        ("Should we share https://www.rednote.com/m/example?ref=2 ?", False),
        ("We have not posted on WeChat yet", False),
        ("XHS is live", True),
        ("小红书已发布", True),
        ("发到小红书了吗？", False),
    ],
)
def test_receipts_are_channel_specific_and_ignore_link_parameters(text, expected):
    assert evidence.receipt(text) is expected


def test_shared_footer_numbers_or_product_names_do_not_identify_a_screenshot(desk, monkeypatch):
    s = desk
    s.scan()
    s.decide()
    (row,) = s.scan()
    tags = " #算力 #AI基础设施 #AgentX #Jalapeno #Rubin #每瓦性能 #深度学习"
    s.d._save(s.d.rows[row["id"]], state="ready", body=ZH + tags, manual=True)
    ocr = ["小红书 笔记预览 Jalapeno Rubin 新品17日上市" + tags, "小红书 发布成功 " + ZH]
    monkeypatch.setattr(feed, "screen_text", lambda *a: ocr.pop(0))
    for i in (8, 9):
        f = dict(id=f"F1111111{i}", mimetype="image/png", user=ME)
        s.insert(msg(i, "", ME, i, files=[f]), channel=R)
        if i == 8:
            assert s.scan()[0]["manual"]
    assert not s.scan()
    assert "发布回执" in s.d.rows[row["id"]]["reason"]


def test_fresh_work_waits_for_value_before_admission_and_expires_without_new_messages(desk):
    s = desk
    assert s.scan() == [] and not s.d.pending(s.allowed)
    assert s.decide() == 1
    (row,) = s.scan()
    assert row["priority"] == 89 and row["validUntil"] and not row["backfill"]
    assert s.scan(s.make()) == [row]
    s.insert(msg(3, "Thanks!"))
    assert s.scan() == [row] and s.decide() == 0
    s.now[0] += 4 * DAY + 1
    assert not s.scan() and not s.d.pending(s.allowed)
    assert s.decide() == 0 and len(s.calls) == 1


def test_low_value_does_not_buy_a_translation_and_other_topics_do_not_invalidate(desk):
    s = desk
    s.scan()
    assert s.decide(rank=50) == 1
    assert not s.scan() and not s.d.rows
    s.insert(msg(2, "posted to XHS about the new GPUs for solar electricity plants", root=2))
    s.scan()
    assert not s.d.history_jobs and not s.d.rows


def test_cross_thread_receipt_with_same_numbers_and_clear_link_but_not_a_different_result(desk):
    s = desk
    s.scan()
    s.decide()
    (row,) = s.scan()
    # A different result may justify a fresh ranking, but never a duplicate decision.
    s.insert(msg(4, TEXT.replace("17x", "2x"), "A", 4), msg(5, "posted to XHS", root=4))
    s.scan()
    assert s.decide() == 1
    assert s.scan()[0]["id"] == row["id"]
    s.insert(msg(6, TEXT, "A", 6), msg(7, "https://xhslink.com/a/result", root=6))
    assert not s.scan()
    assert "小红书" in s.d.rows[row["id"]]["reason"]
    assert not s.d.history_jobs and not s.d.pending(s.allowed)
    s.insert(msg(10, f"<@{ME}> please repost this on WeChat now"))
    assert not s.scan() and s.decide() == 1
    (updated,) = s.scan()
    assert updated["direct"] and updated["platform"] == "微信"


def test_matching_owner_screenshot_outside_original_thread_uses_local_ocr_once(desk, monkeypatch):
    s = desk
    s.scan()
    s.decide()
    (row,) = s.scan()
    s.d._save(s.d.rows[row["id"]], state="ready", body=ZH, title="每瓦性能实测", manual=True)
    reads = []

    def ocr(*args):
        reads.append(args[-1])
        return "小红书 笔记预览 图片编辑 " + ZH

    monkeypatch.setattr(feed, "screen_text", ocr)
    f = dict(id="F11111111", mimetype="image/png", user=ME)
    s.insert(msg(8, "", ME, 8, files=[f]), channel=R)
    assert not s.scan()
    held = s.d.rows[row["id"]]
    assert held["body"] == ZH and held["manual"] and not held["copied_at"]
    assert "预览" in held["reason"] and "已发布" not in held["reason"]
    assert not s.scan(s.make()) and reads == [f["id"]]
    s.db.mark_deleted(R, [ts(8)])
    assert s.scan()[0]["manual"]


def test_disjoint_or_negated_evidence_and_foreign_attachments_are_not_receipts(desk, monkeypatch):
    s = desk
    s.scan()
    s.decide()
    (row,) = s.scan()
    reads = []
    monkeypatch.setattr(feed, "screen_text", lambda *a: reads.append(a[-1]) or "另一个无关主题")
    f = dict(id="F11111111", mimetype="image/png", user=ME)
    s.insert(msg(2, "", ME, files=[f]), msg(3, "not posted on XHS yet", ME))
    assert s.scan() == [row]
    s.insert(
        msg(5, TEXT, "A", 5),
        msg(6, "Did we post on XHS?", root=5),
        msg(7, "", "other", 5, files=[dict(f, id="F22222222")]),
    )
    assert s.scan() == [row] and reads == [f["id"]]


def test_newer_comparison_rechecks_an_existing_keep_once_and_cannot_extend_deadline(desk):
    s = desk
    s.scan()
    s.decide()
    (row,) = s.scan()
    s.now[0] += DAY
    s.insert(
        msg(
            DAY,
            "Updated Jalapeno inference benchmark on Rubin now measures 21x performance per watt.",
            "A",
            DAY,
        )
    )
    s.scan()
    assert s.decide(days=30, rank=91) == 1 and "21x" in s.calls[-1]
    (again,) = s.scan()
    assert again["validUntil"] == row["validUntil"] and again["priority"] == 91
    s.insert(msg(DAY + 1, "thanks", root=DAY))
    s.scan()
    assert not s.d.history_jobs
    s.insert(
        msg(
            DAY + 2, "Newer Jalapeno GPU inference results supersede the previous Rubin benchmark.", root=DAY
        )
    )
    s.scan()
    assert s.decide("stale") == 1 and not s.scan()
    assert not s.d.history_jobs


def test_confirmed_new_post_is_checked_even_if_never_on_the_board(desk):
    s = desk
    s.insert(msg(2, TEXT, "A", 2), msg(3, "Posted to XHS", root=2))
    assert not s.scan() and not s.d.rows and not s.d.history_jobs


def test_reused_request_thread_does_not_transfer_a_previous_posts_receipt():
    via = evidence.key(R, ts(-100))
    item = dict(platform="中文渠道", via=ts(-100), viaCid=R, request=NOW + 10)
    event = dict(
        kind="receipt",
        at=NOW - 20,
        ts=ts(-20),
        sites=["微信"],
        text="Posted to WeChat",
        refs=[],
        official=[],
    )

    def compare(receipt):
        mon = evidence.Monitor(None, {via: dict(events=[receipt])})
        return mon.check(C, ts(0), item, dict(source=TEXT), NOW - DAY, NOW + 10)[1]

    assert compare(event) is None
    assert compare(dict(event, at=NOW + 30, ts=ts(30)))["action"] == "posted"


def test_one_platform_receipt_does_not_finish_a_two_platform_assignment(desk):
    s = desk
    s.insert(msg(2, f"<@{ME}> please repost this on WeChat and XHS now"))
    s.scan()
    s.decide()
    (row,) = s.scan()
    assert row["platform"] == "微信和小红书"
    s.insert(msg(3, "posted to XHS", ME))
    (remaining,) = s.scan()
    assert remaining["platform"] == "微信" and remaining["id"] == row["id"]
    s.insert(msg(4, "公众号已发布", ME))
    assert not s.scan() and not s.d.history_jobs
    s.db.mark_deleted(C, [ts(4)])
    assert s.scan()[0]["platform"] == "微信"


def test_linked_request_ignores_unrelated_attachments_but_respects_delivery():
    from src.services import social_editor

    link = "https://team.slack.com/archives/" + C + "/p" + ts(0).replace(".", "")
    messages = [
        msg(1, f"<@{ME}> please repost this on XHS now {link}"),
        msg(2, "", ME, files=[dict(id="F11111111", mimetype="image/png")]),
    ]
    assert social_editor.referral(messages, ME, dict(continuous=True), C)["platform"] == "小红书"
    assert not social_editor.referral(messages, ME, {}, C)


def test_pending_verdict_cannot_beat_a_withdrawal_or_targeted_posting_receipt(desk):
    s = desk
    assert not s.scan()

    async def race(prompt):
        s.insert(
            msg(
                7,
                "posted on WeChat https://team.slack.com/archives/" + C + "/p" + ts(0).replace(".", ""),
                ME,
                7,
            ),
            channel=R,
        )
        return dict(action="keep", rank=99, days=20, reason="有价值")

    asyncio.run(archive.poll(s.d, race))
    assert not s.scan() and not s.d.rows


def test_explicit_end_day_in_china_and_old_numbers_are_not_renewed_by_refresh(desk):
    s = desk
    s.scan()
    from src.services.social_reports import day

    s.decide(days=20, lastDay=day(s.now[0]))
    (row,) = s.scan()
    assert day(row["validUntil"] - 1) == day(s.now[0])
    s.now[0] = row["validUntil"] + 1
    assert not s.scan() and not s.d.history_jobs
