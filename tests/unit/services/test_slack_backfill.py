"""离线验证 Slack 历史补齐，全部使用虚拟消息和时钟。"""

import httpx
import pytest

from src.services.slack_backfill import run_once, summary

from src.services.slack_inbox import SlackInbox, SlackInboxError, SlackReadOnlyClient, SlackCredentials
from test_slack_store_sync import CID, env, ts


def tick(env, steps=1):
    inbox, _, clock = env
    for _ in range(steps):
        clock.t += 2
        result = run_once(inbox)
    return result


def test_desk_distinguishes_incoming_message_sync_from_older_history_checks(env):
    inbox, slack, clock = env
    slack.add(1)
    tick(env)
    history = summary(inbox)["last_sync"]
    assert history and summary(inbox)["recent_sync"] == 0
    clock.t += 90
    inbox.sync_all()
    checked = clock.t
    before = len(slack.calls)
    assert summary(inbox)["recent_sync"] == checked
    assert summary(inbox)["last_sync"] == history
    assert not summary(inbox)["recent_delayed"]
    clock.t += 330
    assert summary(inbox)["recent_delayed"]
    assert len(slack.calls) == before
    inbox.sync_all()
    assert not summary(inbox)["recent_delayed"]


def test_cold_history_and_unfollowed_replies_resume_on_restart(env):
    inbox, slack, clock = env
    for n in range(450):
        slack.add(n)
    root = slack.add(-1, reply_count=401, latest_reply=ts(850))
    replies = [{"ts": ts(n), "thread_ts": ts(-1)} for n in range(450, 851)]
    original = slack.call

    def pages(method, **params):
        if method == "conversations.replies":
            slack.calls.append((method, params))
            i = int(params.get("cursor", "0"))
            page = [root, *replies][i:i + 200]
            # 部分接口只有 next_cursor
            return {"messages": page, "response_metadata": {"next_cursor": str(i + 200) if i < 400 else ""}}
        return original(method, **params)

    slack.call = pages
    tick(env, 4)
    inbox.db.close()
    restarted = SlackInbox(inbox.store, inbox.cache_dir, client_factory=lambda _: slack, now=clock)
    result = tick((restarted, slack, clock), 5)
    assert result["history_complete"] == result["conversations"] == 1
    assert result["threads"] == result["threads_complete"] == 1
    assert result["gaps"] == 0
    assert restarted.db.conv_state(CID)["complete"]
    assert len(restarted.db.history(CID, limit=None)) == 451
    assert len(restarted.db.thread(CID, ts(-1))) == 402
    assert len(slack.history_calls()) == 3
    assert [p.get("cursor") for m, p in slack.calls if m == "conversations.replies"] == [None, "200", "400"]
    before = len(slack.calls)
    assert summary(restarted)["threads_complete"] == 1
    assert before == len(slack.calls)


def test_old_parent_gets_new_reply_without_subscription(env):
    inbox, slack, clock = env
    root = slack.add(-2_000_000)
    tick(env, 2)
    clock.t += 8 * 86400
    root.update(reply_count=1, latest_reply=ts(900))
    slack.threads[root["ts"]] = [root, {"ts": ts(900), "thread_ts": root["ts"]}]
    tick(env, 4)
    assert inbox.db.message(CID, ts(900))
    assert inbox.db.read_positions() == {}


def test_incomplete_thread_does_not_delete_and_recovers(env):
    inbox, slack, _ = env
    root = slack.add(0, reply_count=2)
    cached = {"ts": ts(2), "thread_ts": ts(0)}
    inbox.db.upsert(CID, [cached], in_history=False)
    original = slack.call

    def partial(method, **params):
        if method == "conversations.replies":
            return {"messages": [root, {"ts": ts(1), "thread_ts": ts(0)}], "has_more": True}
        return original(method, **params)

    slack.call = partial
    inbox.sync_thread(CID, ts(0))
    assert inbox.db.message(CID, ts(2)) == cached
    assert inbox.db.thread_state(CID, ts(0))["full_at"] == 0
    assert summary(inbox)["gaps"] >= 1
    slack.call = original
    slack.threads[ts(0)] = [root, {"ts": ts(1), "thread_ts": ts(0)}, cached]
    assert tick(env, 5)["gaps"] == 0
    assert len(inbox.db.thread(CID, ts(0))) == 3


def test_incremental_gap_is_recovered_without_scrolling(env):
    inbox, slack, _ = env
    slack.add(0)
    inbox.sync_conversation(CID)
    slack.history = [{"ts": ts(n)} for n in range(500, -1, -1)]
    inbox.sync_conversation(CID, force=True)
    assert summary(inbox)["gaps"] >= 1
    tick(env, 6)
    assert len(inbox.db.history(CID, limit=None)) == 501
    assert summary(inbox)["gaps"] == 0


def test_rate_limit_pauses_other_workers_and_honors_retry_after(env):
    inbox, slack, clock = env
    original = slack.call
    http = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={"Retry-After": "125"})))
    limited = SlackReadOnlyClient(SlackCredentials("", ""), http=http)

    def fail(method, **params):
        if method == "conversations.history":
            return limited.call(method, **params)
        return original(method, **params)

    slack.call = fail
    res = tick(env)
    assert res["error"] == "RATE_LIMITED" and res["retry_after"] >= 125
    slack.call = original
    other = SlackInbox(inbox.store, inbox.cache_dir, client_factory=lambda _: slack, now=clock)
    assert run_once(other)["retry_after"] >= 125
    assert not slack.history_calls()
    clock.t += 130
    assert run_once(other)["history_complete"] == 1


def test_legacy_cache_roots_are_indexed_even_before_history_reaches_them(env):
    inbox, slack, clock = env
    old = slack.add(-1, reply_count=1, latest_reply=ts(23))
    inbox.db.upsert(CID, [old], in_history=True)
    inbox.db.set_conv_state(CID, oldest_ts=old["ts"], newest_ts=ts(400), complete=True)
    inbox.db._db.execute("DELETE FROM slack_backfill")  # 模拟旧版只写 messages 表
    for n in range(400):
        slack.add(n)
    slack.threads[ts(-1)] = [old, {"ts": ts(23), "thread_ts": ts(-1)}]
    assert tick(env)["threads"] == 1
    assert tick(env)["threads_complete"] == 1
    assert inbox.db.message(CID, ts(23))["thread_ts"] == ts(-1)


def test_short_final_response_is_a_gap_not_a_deletion(env):
    inbox, slack, clock = env
    root = slack.add(0, reply_count=2)
    cached = {"ts": ts(2), "thread_ts": ts(0)}
    inbox.db.upsert(CID, [cached], in_history=False)
    slack.threads[ts(0)] = [root, {"ts": ts(1), "thread_ts": ts(0)}]
    result = tick(env, 2)
    assert result["error"] == "SHORT_THREAD" and result["gaps"] == 1
    assert inbox.db.message(CID, ts(2)) == cached
    slack.threads[ts(0)].append(cached)
    clock.t += 90
    assert tick(env)["threads_complete"] == 1


def test_old_hidden_conversations_are_reverified_without_changing_sidebar(env):
    inbox, slack, _ = env
    original = slack.call
    dm = "D000000001"
    member = "C000000002"
    left = "C000000003"
    hidden = "D000000002"
    other = "D000000003"
    for channel in (dm, member, left, hidden, other):
        inbox.db.set_conv_state(channel, newest_ts=ts(0), complete=True)

    grant = {
        dm: {"id": dm, "is_im": True, "user": "UAAAAAAAA1", "is_open": False},
        member: {"id": member, "is_member": True, "is_archived": True},
        left: {"id": left, "is_member": False},
        other: {"id": dm, "is_im": True, "user": "UAAAAAAAA1"},
    }

    def call(method, **params):
        if method == "conversations.info" and params["channel"] != CID:
            slack.calls.append((method, params))
            if params["channel"] == hidden:
                raise SlackInboxError("SLACK_ERROR", "channel_not_found")
            return {"channel": grant[params["channel"]]}
        return original(method, **params)

    slack.call = call
    assert [c["id"] for c in inbox.conversations()] == [CID]
    for _ in range(9):
        env[2].t += 31
        res = run_once(inbox)
    assert res["conversations"] == res["history_complete"] == 3
    assert res["legacy_unavailable"] == 3 and res["legacy_pending"] == 0
    assert {p["channel"] for p in slack.history_calls()} == {dm, member, CID}
    assert [c["id"] for c in inbox.conversations()] == [CID]
    assert len([1 for m, p in slack.calls if m == "conversations.info" and p["channel"] != CID]) == 5
    grant[member]["is_member"] = False
    inbox._cache.clear()
    env[2].t += 40
    assert run_once(inbox)["conversations"] <= 2


def test_legacy_probe_respects_rate_limit_and_never_assumes_permission(env):
    inbox, slack, clock = env
    old = "D000000004"
    inbox.db.set_conv_state(old, newest_ts=ts(0))
    original = slack.call

    def rate_limit(method, **params):
        if method == "conversations.info" and params["channel"] == old:
            raise SlackInboxError("RATE_LIMITED", "slow down", 429)
        return original(method, **params)

    slack.call = rate_limit
    assert tick(env)["retry_after"] >= 60
    assert not slack.history_calls()
    slack.call = original
    assert run_once(inbox)["error"] == "RATE_LIMITED"
    clock.t += 61
    assert run_once(inbox)["legacy_unavailable"] == 1
    assert {p["channel"] for p in slack.history_calls()} == {CID}


def test_seed_advances_in_bounded_chunks_and_resumes_after_reopen(env):
    inbox, slack, clock = env
    inbox.db.upsert(CID, [{"ts": ts(n), "thread_ts": ts(-1)} for n in range(600)], in_history=False)
    inbox.db.upsert(CID, [{"ts": ts(700), "reply_count": 1}], in_history=True)
    inbox.db._db.execute("DELETE FROM slack_backfill")
    assert inbox.db.seed_backfill()
    assert inbox.db._db.execute("SELECT position FROM slack_seed").fetchone()[0] == 500
    inbox.db.close()
    second = SlackInbox(inbox.store, inbox.cache_dir, client_factory=lambda _: slack, now=clock)
    assert not second.db.seed_backfill()
    second.db.next_backfill({CID}, clock.t)
    assert summary(second)["threads"] == 1


def test_paginated_channel_does_not_starve_other_channels(env):
    db = env[0].db
    channels = {CID, "C000000002", "C000000003"}
    visited = []
    for now in range(1, 7):
        task = db.next_backfill(channels, now)
        visited.append(task["channel_id"])
        db.save_backfill(task, now, 0, cursor="more")
    assert set(visited[:3]) == channels and set(visited[3:]) == channels


def test_large_backlog_respects_scope_and_does_not_sort_all_pending_rows(env):
    db = env[0].db
    db._db.execute(
        """WITH RECURSIVE seq(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM seq WHERE n<30000)
           INSERT INTO slack_backfill(channel_id, thread_ts, complete, due)
           SELECT CASE WHEN n%2 THEN ? ELSE 'C000000002' END, printf('%010d', n), n%3=0,
           CASE WHEN n%3=0 THEN 9999 ELSE 0 END FROM seq""", (CID,),
    )
    db.next_backfill({CID}, 1)
    db._db.execute("UPDATE slack_worker SET prefer_thread=1")
    # 使用 SQLite 指令数，避免硬件和并发导致耗时断言偶发失败。
    db._db.set_progress_handler(lambda: 1, 15000)
    try:
        task = db.next_backfill({CID}, 2)
    finally:
        db._db.set_progress_handler(None, 0)
    assert task["channel_id"] == CID and task["thread_ts"] == "0000029999"
    assert db.backfill_summary()["threads"] == 15000
    assert db.backfill_summary()["threads_complete"] == 5000


def test_legacy_complete_with_68_of_69_replies_is_found_and_repaired(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=69, latest_reply=ts(69))
    replies = [{"ts": ts(n), "thread_ts": ts(0)} for n in range(1, 70)]
    slack.threads[ts(0)] = [root, *replies]
    assert tick(env, 2)["threads_complete"] == 1
    # 模拟旧版本已将一条正常回复标删，根帖和队列签名未动。
    inbox.db._db.execute("UPDATE messages SET deleted=1 WHERE ts=?", (ts(9),))
    assert len(inbox.db.thread(CID, ts(0))) == 69  # 含根消息
    clock.t += 360
    tick(env, 2)
    assert inbox.db.message(CID, ts(9))
    assert summary(inbox)["threads_complete"] == 1
    assert len([1 for m, _ in slack.calls if m == "conversations.replies"]) == 2


def test_foreground_refresh_does_not_delete_or_report_complete_on_short_page(env):
    inbox, slack, _ = env
    root = slack.add(0, thread_ts=ts(0), reply_count=2, latest_reply=ts(2))
    replies = [{"ts": ts(n), "thread_ts": ts(0)} for n in (1, 2)]
    slack.threads[ts(0)] = [root, *replies]
    assert tick(env, 2)["threads_complete"] == 1
    slack.threads[ts(0)].pop(1)
    inbox.sync_thread(CID, ts(0), force=True)
    assert inbox.db.message(CID, ts(1))
    assert summary(inbox)["threads_complete"] == 0
    assert tick(env)["gaps"] == 1  # 旧的缓存不能冒充 Slack 本次实际返回的回复
    slack.threads[ts(0)] = [root, *replies]
    env[2].t += 90
    assert tick(env)["threads_complete"] == 1


def test_partial_incremental_checks_local_rows_even_when_root_signature_is_unchanged(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=2, latest_reply=ts(2))
    slack.threads[ts(0)] = [root, {"ts": ts(1), "thread_ts": ts(0)}, {"ts": ts(2), "thread_ts": ts(0)}]
    tick(env, 2)
    inbox.db._db.execute("DELETE FROM messages WHERE ts=?", (ts(1),))
    clock.t += 35
    inbox.sync_thread(CID, ts(0))
    assert summary(inbox)["threads_complete"] == 0
    assert tick(env)["threads_complete"] == 1
    assert inbox.db.message(CID, ts(1))


def test_slack_missing_latest_does_not_retry_forever_or_count_root_as_reply(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=1, latest_reply=ts(2))
    slack.threads[ts(0)] = [root, {"ts": ts(1), "thread_ts": ts(0)}]
    assert tick(env, 2)["gaps"] == 1
    for _ in range(6):
        clock.t += 1800
        tick(env)
    assert len([1 for m, _ in slack.calls if m == "conversations.replies"]) == 3
    assert summary(inbox)["threads_complete"] == 0
    root.update(reply_count=2, latest_reply=ts(3))
    slack.threads[ts(0)].append({"ts": ts(3), "thread_ts": ts(0)})
    inbox.db.upsert(CID, [root], in_history=True)
    clock.t += 31  # 上一轮没有就绪任务时 worker 会短暂休眠
    assert tick(env)["threads_complete"] == 1


def test_shorter_replies_header_cannot_silently_lower_requirement(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=2, latest_reply=ts(2))
    slack.threads[ts(0)] = [{**root, "reply_count": 1}, {"ts": ts(2), "thread_ts": ts(0)}]
    for _ in range(5):
        tick(env, 2)
        clock.t += 600
        inbox.db.upsert(CID, [root], in_history=True)
    assert summary(inbox)["gaps"] == 1 and summary(inbox)["threads_complete"] == 0
    assert len([1 for m, _ in slack.calls if m == "conversations.replies"]) == 3


def test_short_multipage_does_not_reset_retry_counter_on_first_page(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=2, latest_reply=ts(2))
    original = slack.call

    def pages(method, **params):
        if method == "conversations.replies":
            slack.calls.append((method, params))
            if params.get("cursor"):
                return {"messages": [{"ts": ts(2), "thread_ts": ts(0)}]}
            return {"messages": [root], "response_metadata": {"next_cursor": "p2"}}
        return original(method, **params)

    slack.call = pages
    tick(env)
    for _ in range(6):
        clock.t += 600
        tick(env, 2)
    assert summary(inbox)["gaps"] == 1 and summary(inbox)["threads_complete"] == 0
    assert len([1 for m, _ in slack.calls if m == "conversations.replies"]) == 6


def test_missing_root_is_not_hidden_by_all_locally_cached_replies(env):
    inbox, slack, clock = env
    root = slack.add(0, thread_ts=ts(0), reply_count=1, latest_reply=ts(1))
    slack.threads[ts(0)] = [root, {"ts": ts(1), "thread_ts": ts(0)}]
    assert tick(env, 2)["threads_complete"] == 1
    inbox.db.mark_deleted(CID, [ts(0)])
    slack.threads[ts(0)] = slack.threads[ts(0)][1:]
    clock.t += 360
    result = tick(env)
    assert result["error"] == "ROOT_MISSING" and result["threads_complete"] == 0
    assert result["gaps"] == 1


def test_root_alone_cannot_satisfy_unknown_reply_count(env):
    inbox, slack, _ = env
    root = slack.add(0, thread_ts=ts(0), latest_reply=ts(1))
    slack.threads[ts(0)] = [root]
    result = tick(env, 2)
    assert result["gaps"] == 1 and result["threads_complete"] == 0


def test_changed_credentials_never_reuse_bound_store(env):
    inbox, slack, clock = env
    slack.add(0)
    tick(env)
    old = inbox.store.load()
    original = slack.call

    def another(method, **params):
        if method == "auth.test":
            return {"team_id": "TOTHER", "user_id": "UOTHER"}
        return original(method, **params)

    slack.call = another
    with pytest.raises(SlackInboxError, match="账号"):
        inbox.save_credentials("xoxc-new", "xoxd-new")
    assert old == inbox.store.load()
    inbox.store.save("xoxc-new", "xoxd-new")
    assert not inbox.status()["ok"]
    restarted = SlackInbox(inbox.store, inbox.cache_dir, client_factory=lambda _: slack, now=clock)
    clock.t += 500
    assert run_once(restarted)["error"] == "ACCOUNT_MISMATCH"
    assert len(slack.history_calls()) == 1
