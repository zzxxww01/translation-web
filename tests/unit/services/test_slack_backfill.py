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
