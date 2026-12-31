"""Slack 本地副本补齐。一轮最多一页历史或回复，等待由调用方负责。"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict

from src.services.slack_inbox import CONVERSATION_ID_RE, HIDDEN_DM_USERS, SlackInbox, SlackInboxError

from src.services.slack_store import thread_requirements

logger = logging.getLogger(__name__)

# 即使老根帖原来没有回复，也需要定期巡查。只在回复数或最后回复变化时重取讨论串。
HISTORY_RECHECK = 86400
THREAD_RECHECK = 30 * 86400
PAGE_SIZE = 200


def summary(inbox: SlackInbox) -> Dict[str, Any]:
    """只读本地统计。complete 仅表示授权列表内已走到末页，不代表整个工作区。"""
    state = inbox.db.backfill_summary()
    delay = max(1, math.ceil(state["available"] - inbox._now()))
    legacy = inbox._cache.get("backfill_legacy", 600) or {"legacy_pending": 0, "legacy_unavailable": 0}
    history = {k: state[k] for k in ("conversations", "history_complete", "threads", "threads_complete",
                                     "gaps", "last_sync", "error")}
    return history | {"retry_after": delay} | inbox.recent_sync_status() | legacy


def _legacy_allowed(inbox: SlackInbox, channel: str, me: str) -> bool:
    """本地存在不等于仍可读取。跳过非成员频道、身份不符、机器人及权限不明的会话。"""
    try:
        info = inbox.client().call("conversations.info", channel=channel).get("channel") or {}
    except SlackInboxError as exc:
        if exc.code == "SLACK_ERROR":
            return False
        raise
    if info.get("id") != channel or info.get("is_member") is False:
        return False
    if channel.startswith("D"):
        peer = info.get("user")
        return bool(info.get("is_im") and peer and peer != me and peer not in HIDDEN_DM_USERS
                    and not inbox.user(peer).get("is_bot"))
    return info.get("is_member") is True


def _scope(inbox: SlackInbox, me: str) -> set:
    """显示列表不变。只从已同步过的会话里每轮补验一个，凭证刷新立即失效。"""
    source = inbox._cache.get("backfill_scope", 60)
    if source is None:
        visible = {c["id"] for c in inbox.conversations()}
        old = {c for c in inbox.db.known_channels() if CONVERSATION_ID_RE.fullmatch(c)} - visible
        source = (visible, old)
        inbox._cache.put("backfill_scope", source)
    visible, old = source
    checked = inbox._cache.get("backfill_checked", 600) or {}
    now = inbox._now()
    checked = {c: check for c, check in checked.items() if c in old and check[0] > now}
    pending = sorted(old - checked.keys())
    if pending:
        channel = pending.pop(0)
        checked[channel] = (now + 600, _legacy_allowed(inbox, channel, me))
    allowed = {c for c, (_, ok) in checked.items() if ok}
    inbox._cache.put("backfill_checked", checked)
    inbox._cache.put("backfill_legacy", {"legacy_pending": len(pending),
                                        "legacy_unavailable": len(checked) - len(allowed)})
    return visible | allowed


def _page(inbox: SlackInbox, job: dict) -> None:
    db = inbox.db
    channel, root = job["channel_id"], job["thread_ts"]
    params = {"channel": channel, "limit": PAGE_SIZE}
    if root:
        params["ts"] = root
    if job["cursor"]:
        params["cursor"] = job["cursor"]
    elif job["edge"]:
        params["oldest" if root else "latest"] = job["edge"]
    method = "conversations.replies" if root else "conversations.history"
    data = inbox.client().call(method, **params)
    now = inbox._now()
    rows = data.get("messages")
    if not isinstance(rows, list) or any(not m.get("ts") for m in rows):
        raise SlackInboxError("SLACK_BAD_RESPONSE", "没有获得有效页")
    cursor = (data.get("response_metadata") or {}).get("next_cursor") or ""
    more = bool(cursor or data.get("has_more"))
    stamps = [str(m["ts"]) for m in rows]
    # Slack 可能仅给 has_more，回复按时间升序，频道按降序。时间边界也可用来恢复过期游标。
    edge = (max if root else min)(stamps, key=float, default=job["edge"])
    if more and not (cursor and cursor != job["cursor"]):
        if not edge or (job["edge"] and (float(edge) - float(job["edge"])) * (1 if root else -1) <= 0):
            raise SlackInboxError("PAGE_STALLED", "分页未前进")
        cursor = ""

    if root:
        first = not (job["edge"] or job["cursor"])
        if first and root not in stamps:
            raise SlackInboxError("ROOT_MISSING", "缺少讨论串根消息")
        expected, latest = thread_requirements(job["signature"])
        header = next((m for m in rows if m["ts"] == root), None)
        if header and (int(header.get("reply_count") or 0) < expected
                       or (latest and str(header.get("latest_reply") or "") < latest)):
            # 回复接口有时只返回较旧的根。不能让它降低历史接口给出的要求、重置退避。
            rows = [m for m in rows if m["ts"] != root]
        inbox._store_thread(channel, root, rows)
        if not more:
            # 单页直接核对实际响应，不能拿缓存或并发写入的旧回复填数。
            replies = {m["ts"] for m in rows if m["ts"] != root and m.get("thread_ts") == root}
            short = first and (len(replies) < max(1, expected) or (latest and latest not in replies))
            if short or not db.finish_thread(job, now, edge or root):
                raise SlackInboxError("SHORT_THREAD", "回复条数不足，需重新核对")
    else:
        db.upsert(channel, rows, in_history=True)
        db.merge_history(channel, stamps, not more)
    delay = 0 if more else THREAD_RECHECK if root else HISTORY_RECHECK
    db.save_backfill(job, now, delay, cursor=cursor if more else "", edge=edge if more else "", done=not more)


def run_once(inbox: SlackInbox) -> Dict[str, Any]:
    """供后台进程循环调度，单次调用不 sleep，不预取附件，不推进用户已读。"""
    db = inbox.db
    if not db.claim_backfill(inbox._now()):
        return summary(inbox)
    delay, error, job, success = 1, "", None, False
    try:
        scope = _scope(inbox, inbox.auth()["user_id"])
        seeding = db.seed_backfill()
        auditing = db.audit_threads(scope, inbox._now())
        job = db.next_backfill(scope, inbox._now())
        if job is None:
            pending = (inbox._cache.get("backfill_legacy", 600) or {}).get("legacy_pending")
            delay = 1 if pending or seeding or auditing else 30
        else:
            job["started"] = job["started"] or inbox._now()
            _page(inbox, job)
            success = True
        if inbox._boot().get("unavailable"):
            error = "INCOMPLETE_SCOPE"
    except Exception as exc:
        error = exc.code if isinstance(exc, SlackInboxError) else "SYNC_ERROR"
        if not isinstance(exc, SlackInboxError):
            logger.warning("Slack 历史同步失败 (%s)", type(exc).__name__)
        if error == "RATE_LIMITED":
            delay = max(60, getattr(exc, "retry_after", 60))
        elif error in {"CREDENTIALS_EXPIRED", "CREDENTIALS_MISSING", "ACCOUNT_MISMATCH"}:
            delay = 300
        elif job is None or error in {"SLACK_UNREACHABLE", "SLACK_BAD_RESPONSE"}:
            delay = min(300, 5 * 2 ** min(db.backfill_summary()["failures"], 6))
        else:
            # 某个频道或讨论串失败不影响其余来源，过期游标退回到时间边界。
            if error in {"SHORT_THREAD", "PAGE_STALLED"}:
                job.update(cursor="", edge="", started=0)
            invalid = error == "INVALID_CURSOR"
            retry = 1 if invalid else min(3600, 60 * 2 ** min(job["attempts"], 6))
            # Slack 有时长期只返回部分回复。三次仍无变化就保留缺口等次日巡检，
            # 根帖签名发生变化时 upsert 仍会立即重新入队。
            if error in {"SHORT_THREAD", "ROOT_MISSING", "PAGE_STALLED"} and job["attempts"] >= 2:
                retry = HISTORY_RECHECK
            db.save_backfill(job, inbox._now(), retry, cursor="" if invalid else job["cursor"],
                             edge=job["edge"], error=error)
    finally:
        db.release_backfill(inbox._now(), delay, error, success)
    return summary(inbox)
