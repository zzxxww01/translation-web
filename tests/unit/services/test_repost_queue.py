"""「待搬运」清单：建议解析、状态、自动翻的候选、跳过记录。"""

from src.services import repost_queue as rq
from src.services.slack_ai import parse_extraction

CID = "C07BZ1KFT29"
NOW = 1_800_000_000.0


def post(ago_s):
    return {"channel_id": CID, "thread_ts": f"{NOW - ago_s:.6f}"}


def test_parse_suggestion_and_extraction_carry_it():
    assert rq.parse_suggestion({"verdict": "english", "reason": " 图里就是全部 "}) == {"verdict": "english", "reason": "图里就是全部"}
    assert rq.parse_suggestion({"verdict": "maybe"}) is None and rq.parse_suggestion(None) is None
    out = parse_extraction({"has_post": True, "source_text": "x", "repost": {"verdict": "skip", "reason": "纯转发"}}, [])
    assert out["repost"] == {"verdict": "skip", "reason": "纯转发"}
    assert parse_extraction({"has_post": True, "source_text": "x"}, [])["repost"] is None


def test_item_state_priority():
    s = rq.item_state
    assert s({"sent": True}, running=False, skipped=True, settled=True) == "skipped"
    assert s({"sent": True, "versions": 1}, running=True, skipped=False, settled=True) == "sent"
    assert s(None, running=True, skipped=False, settled=True) == "running"
    assert s({"no_post": True}, running=False, skipped=False, settled=True) == "no_post"
    assert s({"versions": 2}, running=False, skipped=False, settled=True) == "ready"
    assert s({"versions": 0}, running=False, skipped=False, settled=True) == "failed"
    assert s(None, running=False, skipped=False, settled=False) == "waiting"
    assert s(None, running=False, skipped=False, settled=True) == "queued"


def test_build_queue_and_auto_candidates():
    posts = [post(60), post(3600), post(7200), post(9000)]
    keys = [f"{CID}:{p['thread_ts']}" for p in posts]
    index = {keys[1]: {"versions": 1, "sent": True, "repost": {"verdict": "post", "reason": ""}}}
    skips = {keys[3]: NOW}
    items = rq.build_queue(posts, index, {keys[2]}, skips, NOW)
    assert [i["state"] for i in items] == ["waiting", "sent", "running", "skipped"]
    assert [i["done"] for i in items] == [False, True, False, True]
    assert items[1]["suggestion"] == {"verdict": "post", "reason": ""}
    reel = {**post(5000), "media_links": [{"kind": "video", "file_id": "F0VIDEO01", "label": "reel.mp4"}]}
    plain = post(5001)
    no_post = {f"{CID}:{p['thread_ts']}": {"no_post": True} for p in (reel, plain)}
    assert [(i["state"], i["done"]) for i in rq.build_queue([reel, plain], no_post, set(), {}, NOW)] == [
        ("no_post", False), ("no_post", True)]
    # 刚发的、有稿子的、跳过的不翻；旧的先翻
    assert rq.auto_candidates(posts + [post(8000)], index, skips, NOW) == [
        (CID, post(8000)["thread_ts"]), (CID, posts[2]["thread_ts"])]


def test_skips_round_trip_and_validation(tmp_path):
    path = tmp_path / "skips.json"
    ts = f"{NOW:.6f}"
    rq.set_skipped(path, CID, ts, True, now=NOW)
    assert rq.load_skips(path) == {f"{CID}:{ts}": NOW}
    rq.set_skipped(path, CID, "1700000000.000001", True, now=NOW + rq.SKIP_KEEP_S + 10)  # 顺手清掉 30 天前的
    assert list(rq.load_skips(path)) == [f"{CID}:1700000000.000001"]
    rq.set_skipped(path, CID, "1700000000.000001", False)
    assert rq.load_skips(path) == {}
    try:
        rq.set_skipped(path, "../x", ts, True)
        raise AssertionError("应该报错")
    except rq.RepostError:
        pass
