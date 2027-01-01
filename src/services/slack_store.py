"""
Slack 消息的本地副本（SQLite，data/slack_cache/slack.db）。

存 Slack 原样返回的消息 JSON，读的时候再转换（用户名、链接这些随时可能变）。每个会话记下
「本地最新到哪条」「最早到哪条」「历史是否已拉全」，同步时只向 Slack 要比最新那条更新的消息；
往前翻页时本地没有的才去 Slack 补。thread 同理按 thread 记录。

只是缓存：删掉 slack.db 不丢任何东西，下次打开会重新从 Slack 拉。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    channel_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    ts_num REAL NOT NULL,
    thread_ts TEXT,
    -- 1 = 出现在频道主消息流里（conversations.history 返回的：普通消息、thread 根、广播到频道的回复）
    in_history INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    raw TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (channel_id, ts)
);
CREATE INDEX IF NOT EXISTS idx_history ON messages (channel_id, in_history, ts_num);
CREATE INDEX IF NOT EXISTS idx_thread ON messages (channel_id, thread_ts, ts_num);
CREATE INDEX IF NOT EXISTS idx_visible_replies ON messages (channel_id, thread_ts, ts)
    WHERE deleted=0 AND ts!=thread_ts;

-- Every authorized channel has its own cursor. Changes and invalidation
-- commit atomically, including bulk history repair and soft deletion.
CREATE TABLE IF NOT EXISTS social_channels (cid TEXT PRIMARY KEY, mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS social_imports (cid TEXT NOT NULL, batch TEXT NOT NULL, PRIMARY KEY(cid,batch));
CREATE TABLE IF NOT EXISTS social_topics (
    cid TEXT NOT NULL, root TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 1,
    checked INTEGER NOT NULL DEFAULT 0, verdict TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}', PRIMARY KEY (cid, root)
);
CREATE INDEX IF NOT EXISTS social_dirty ON social_topics(cid,root) WHERE checked!=rev;
CREATE INDEX IF NOT EXISTS social_ready ON social_topics(cid,verdict);
CREATE TRIGGER IF NOT EXISTS social_insert AFTER INSERT ON messages
WHEN EXISTS (SELECT 1 FROM social_channels WHERE cid=NEW.channel_id)
BEGIN
    INSERT INTO social_topics(cid,root) VALUES(NEW.channel_id,coalesce(nullif(NEW.thread_ts,''),NEW.ts))
    ON CONFLICT(cid,root) DO UPDATE SET rev=rev+1;
END;
-- Slack regenerates block_id on refresh. Keep the full cache up to date without
-- invalidating decisions on layout, reactions or read position. Replace the old
-- trigger atomically without resetting existing topic revisions or approvals.
BEGIN IMMEDIATE;
DROP TRIGGER IF EXISTS social_update;
CREATE TRIGGER IF NOT EXISTS social_update_v2 AFTER UPDATE OF raw,deleted,thread_ts ON messages
WHEN EXISTS (SELECT 1 FROM social_channels WHERE cid=NEW.channel_id)
 AND (OLD.deleted!=NEW.deleted OR OLD.thread_ts IS NOT NEW.thread_ts OR
      (OLD.raw!=NEW.raw AND
       json_extract(OLD.raw,'$.user','$.text','$.edited.ts','$.reply_count','$.latest_reply','$.files','$.attachments')
       IS NOT
       json_extract(NEW.raw,'$.user','$.text','$.edited.ts','$.reply_count','$.latest_reply','$.files','$.attachments')))
BEGIN
    INSERT INTO social_topics(cid,root) VALUES(NEW.channel_id,coalesce(nullif(NEW.thread_ts,''),NEW.ts))
    ON CONFLICT(cid,root) DO UPDATE SET rev=rev+1;
    UPDATE social_topics SET rev=rev+1 WHERE cid=OLD.channel_id AND root=coalesce(nullif(OLD.thread_ts,''),OLD.ts)
        AND root!=coalesce(nullif(NEW.thread_ts,''),NEW.ts);
END;
COMMIT;
CREATE TRIGGER IF NOT EXISTS social_delete AFTER DELETE ON messages
BEGIN
    UPDATE social_topics SET rev=rev+1 WHERE cid=OLD.channel_id AND root=coalesce(nullif(OLD.thread_ts,''),OLD.ts);
END;

CREATE TABLE IF NOT EXISTS conv_state (
    channel_id TEXT PRIMARY KEY,
    newest_ts TEXT,           -- 本地主消息流里最新的一条
    oldest_ts TEXT,           -- 本地主消息流里最早的一条
    complete INTEGER NOT NULL DEFAULT 0,  -- 更早的历史已经拉全
    refreshed_at REAL NOT NULL DEFAULT 0  -- 上次重拉最近几天（补编辑、删除、回复数）的时间
);

-- 翻译服务自己的已读位置（Slack 是只读的，不往回写）。thread_ts 为空串表示整个会话
CREATE TABLE IF NOT EXISTS read_state (
    channel_id TEXT NOT NULL,
    thread_ts TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (channel_id, thread_ts)
);

CREATE TABLE IF NOT EXISTS thread_state (
    channel_id TEXT NOT NULL,
    thread_ts TEXT NOT NULL,
    newest_ts TEXT,           -- 本地这个 thread 里最新的一条
    fetched_at REAL NOT NULL DEFAULT 0,
    full_at REAL NOT NULL DEFAULT 0,      -- 上次整个 thread 重拉的时间
    PRIMARY KEY (channel_id, thread_ts)
);

-- 旧库第一次经 auth.test 确认后绑定。不能把其他工作区或用户的消息混入本库。
CREATE TABLE IF NOT EXISTS cache_owner (
    id INTEGER PRIMARY KEY CHECK(id=1), team TEXT NOT NULL, user TEXT NOT NULL
);

-- 一个任务代表一个会话的历史或一条讨论串。游标失效时从时间边界继续。
CREATE TABLE IF NOT EXISTS slack_backfill (
    channel_id TEXT NOT NULL, thread_ts TEXT NOT NULL DEFAULT '',
    signature TEXT NOT NULL DEFAULT '', cursor TEXT NOT NULL DEFAULT '', edge TEXT NOT NULL DEFAULT '',
    started REAL NOT NULL DEFAULT 0, touched REAL NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(channel_id, thread_ts)
);
CREATE INDEX IF NOT EXISTS idx_slack_due ON slack_backfill(due, touched);
CREATE INDEX IF NOT EXISTS idx_slack_pending ON slack_backfill
    (channel_id, (cursor!='') DESC, touched, thread_ts DESC, due) WHERE thread_ts!='' AND complete=0;
CREATE INDEX IF NOT EXISTS idx_slack_progress ON slack_backfill
    (channel_id, complete, due, thread_ts) WHERE thread_ts!='';
CREATE INDEX IF NOT EXISTS idx_slack_gaps ON slack_backfill(channel_id) WHERE error!='';
CREATE TABLE IF NOT EXISTS slack_worker (
    id INTEGER PRIMARY KEY CHECK(id=1), available REAL NOT NULL DEFAULT 0,
    last_sync REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
    failures INTEGER NOT NULL DEFAULT 0, prefer_thread INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO slack_worker (id) VALUES (1);
CREATE TABLE IF NOT EXISTS slack_scope (channel_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS slack_seed (id INTEGER PRIMARY KEY CHECK(id=1), position INTEGER NOT NULL);
INSERT OR IGNORE INTO slack_seed VALUES (1, 0);
"""


def thread_requirements(signature: str) -> tuple[int, str]:
    count, _, latest = signature.partition(":")
    return (int(count) if count.isdigit() else 0, "" if latest == "None" else latest)


def _num(ts: Any) -> float:
    try:
        return float(ts)
    except (TypeError, ValueError):
        return 0.0


class SlackStore:
    def __init__(self, path: Path, now=time.time):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._now = now
        self._lock = threading.Lock()
        self._audit_before: Dict[str, str] = {}
        self._audit_due = 0.0
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)
        self._social_watch = (frozenset(), None)

    def watch_social(self, channels, notify):
        """Notify the running review worker after a material local commit, even with no clients."""
        self._social_watch = (frozenset(channels), notify)

    def watching(self, cid):
        return cid in self._social_watch[0]

    def _notify_social(self, cid):
        channels, callback = self._social_watch
        if callback is not None and cid in channels:
            with self._lock:
                dirty = self._db.execute(
                    "SELECT 1 FROM social_topics INDEXED BY social_dirty WHERE cid=? AND checked!=rev LIMIT 1",
                    (cid,),
                ).fetchone()
            if dirty:
                callback()

    def draft_refresh(self, visible, now, limit):
        """Bounded rotation, including edits to replies with unchanged counts."""
        channels = sorted(self._social_watch[0].intersection(visible))
        if not channels or limit <= 0:
            return []
        keys = ",".join("?" for _ in channels)
        with self._lock:
            return list(
                self._db.execute(
                    f"""SELECT s.cid,s.root FROM social_topics s
                LEFT JOIN thread_state t ON t.channel_id=s.cid AND t.thread_ts=s.root
                WHERE s.cid IN ({keys}) AND s.verdict IN ('go','missing_source','gap') AND s.checked=s.rev
                  AND (json_extract(s.detail,'$.completeOnly')=1 OR json_extract(s.detail,'$.watchDraft')=1)
                  AND coalesce(t.fetched_at,0) < ?
                  AND coalesce(t.full_at,0) < ? - CASE WHEN json_extract(s.detail,'$.historyOnly')=1
                    THEN 21600 ELSE 600 END
                ORDER BY coalesce(json_extract(s.detail,'$.historyOnly'),0),coalesce(t.full_at,0),s.root DESC
                LIMIT ?""",
                    (*channels, now - 90, now, limit),
                )
            )

    def recent_social_gaps(self, cid, since, limit):
        """Recent conversation roots with a new reply signature, independent of subscriptions."""
        if limit <= 0 or not self.watching(cid):
            return []
        with self._lock:
            candidates = self._db.execute(
                """SELECT thread_ts,signature FROM slack_backfill
                   WHERE channel_id=? AND thread_ts!='' AND complete=0 AND touched=0 AND due=0
                   AND cursor='' AND started=0 AND CAST(thread_ts AS REAL)>=?
                   ORDER BY thread_ts DESC LIMIT 50""", (cid, since))
            return [(t,sig) for t,sig in candidates if not self._covered(cid,t,sig)][:limit]

    def finish_social_gap(self, cid, root, signature, now):
        """Only a complete fresh read may retire the same pending history job."""
        with self._lock:
            if not self._covered(cid, root, signature, now):
                return
            self._db.execute(
                """UPDATE slack_backfill SET complete=1, touched=?, due=?, attempts=0, error=''
                   WHERE channel_id=? AND thread_ts=? AND signature=? AND complete=0
                   AND touched=0 AND due=0 AND started=0 AND cursor=''""",
                (now, now + 30 * 86400, cid, root, signature))

    def social_changes(self, cid, limit=256, *, mode="social", since=None, include=()):
        """Seed the selected range once. Normal polling reads the dirty index only."""
        with self._lock:
            if not self._db.execute("SELECT 1 FROM social_channels WHERE cid=? AND mode=?", (cid, mode)).fetchone():
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    self._db.execute("INSERT INTO social_channels VALUES(?,?) ON CONFLICT(cid) "
                                     "DO UPDATE SET mode=excluded.mode", (cid, mode))
                    if since is None:
                        self._db.execute("UPDATE social_topics SET rev=rev+1 WHERE cid=?", (cid,))
                        self._db.execute("""INSERT OR IGNORE INTO social_topics(cid,root)
                            SELECT DISTINCT channel_id,coalesce(nullif(thread_ts,''),ts)
                            FROM messages WHERE channel_id=? AND deleted=0""", (cid,))
                    else:
                        # Only recheck existing drafts and messages in the configured Slack intake window.
                        self._db.execute("""INSERT INTO social_topics(cid,root)
                            SELECT DISTINCT channel_id,coalesce(nullif(thread_ts,''),ts)
                            FROM messages WHERE channel_id=? AND deleted=0 AND ts_num>=?
                            ON CONFLICT(cid,root) DO UPDATE SET rev=rev+1""", (cid, since))
                        self._db.executemany("""INSERT INTO social_topics(cid,root) VALUES(?,?)
                            ON CONFLICT(cid,root) DO UPDATE SET rev=rev+1""", ((cid,t) for t in include))
                    self._db.execute("COMMIT")
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise
            return [tuple(r) for r in self._db.execute(
                "SELECT root,rev FROM social_topics WHERE cid=? AND checked!=rev ORDER BY root DESC LIMIT ?",
                (cid, limit))]

    def seed_topics(self, cid, batches):
        """Install verified backfills by root once, without invalidating unrelated conversations."""
        with self._lock:
            for batch, roots in batches.items():
                if self._db.execute("SELECT 1 FROM social_imports WHERE cid=? AND batch=?", (cid, batch)).fetchone():
                    continue
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    if self._db.execute("INSERT OR IGNORE INTO social_imports VALUES (?,?)", (cid, batch)).rowcount:
                        self._db.executemany("""INSERT INTO social_topics(cid,root) VALUES(?,?)
                            ON CONFLICT(cid,root) DO UPDATE SET rev=rev+1""", [(cid, t) for t in roots])
                    self._db.execute("COMMIT")
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise

    def seed_bundled_misses(self, cid, since):
        """Recheck only cached misses with multiple counters. Consume once in seed_topics' transaction."""
        def candidates():
            for row in self._db.execute("""
                SELECT t.root FROM social_topics t
                WHERE t.cid=? AND t.checked=t.rev AND t.verdict='missing_source'
                AND EXISTS (
                    SELECT 1 FROM messages m WHERE m.channel_id=t.cid AND m.deleted=0
                    AND (m.thread_ts=t.root OR m.ts=t.root) AND m.ts_num>=?
                    AND instr(json_extract(m.raw,'$.text'), char(10))>0
                    AND replace(json_extract(m.raw,'$.text'),' ','') GLOB '*[0-9]/[0-9]*[0-9]/[0-9]*'
                )""", (cid, since)):
                yield row[0]

        self.seed_topics(cid, {"bundled-copy-v1": candidates()})

    def social_jobs(self, cid, now):
        with self._lock:
            return [(cid, root, rev, json.loads(detail)) for root, rev, detail in self._db.execute(
                """SELECT root,rev,detail FROM social_topics WHERE cid=? AND verdict='judge' AND checked=rev
                   AND coalesce(json_extract(detail,'$.retry'),0)<=?
                   ORDER BY json_extract(detail,'$.direct') DESC, root DESC LIMIT 3""", (cid, now))]

    def social_resolve(self, cid, root, rev, result):
        with self._lock:
            return bool(self._db.execute(
                """UPDATE social_topics SET verdict=?,detail=? WHERE cid=? AND root=?
                   AND checked=rev AND rev=? AND verdict='judge'""",
                (result["state"], json.dumps(result, ensure_ascii=False), cid, root, rev)).rowcount)

    def social_checked(self, cid, root, rev, result):
        with self._lock:
            return bool(self._db.execute(
                """UPDATE social_topics SET checked=rev,verdict=?,detail=?
                   WHERE cid=? AND root=? AND rev=? AND checked!=rev""",
                (result["state"], json.dumps(result, ensure_ascii=False), cid, root, rev)).rowcount)

    def recent_social_versions(self, channels, since):
        """Only load revision numbers, including old threads with recent replies.
        Unregistered conversations use the local write time until their first scan.
        """
        with self._lock:
            return {
                (cid, t): rev for cid in channels for t, rev in self._db.execute(
                    """SELECT m.root,coalesce(s.rev,m.last_change) FROM (
                         SELECT coalesce(nullif(thread_ts,''),ts) AS root,max(updated_at) AS last_change
                         FROM messages WHERE channel_id=? AND in_history IN (0,1)
                           AND deleted=0 AND ts_num>=? GROUP BY coalesce(nullif(thread_ts,''),ts)
                       ) AS m LEFT JOIN social_topics s ON s.cid=? AND s.root=m.root""",
                    (cid, since, cid))
            }

    def publication_reports(self, channels, owner, since, changed_after=0):
        """Only the connected account's note exports and publication reports."""
        with self._lock:
            return [(c, json.loads(r[0])) for c in channels for r in self._db.execute(
                """SELECT raw FROM messages WHERE channel_id=? AND deleted=0 AND ts_num>=? AND updated_at>=?
                   AND json_extract(raw,'$.user')=?
                   AND (instr(lower(json_extract(raw,'$.text')),'top content:')>0
                        OR instr(json_extract(raw,'$.text'),'月报')>0
                        OR instr(lower(json_extract(raw,'$.files')),'.csv')>0
                        OR instr(lower(json_extract(raw,'$.files')),'.xlsx')>0)""", (c, since, changed_after, owner))]

    def monthly_messages(self, cid, owner, since, *, deliveries):
        """Only the connected user's reporting receipts or explicit distribution signals."""
        match = ("instr(lower(text), 'followers:')>0 AND instr(lower(text), 'wechat')>0"
                 if deliveries else "instr(lower(text), 'wechat')>0 OR instr(text, '小红书')>0")
        with self._lock:
            return [dict(row) for row in self._db.execute(
                f"""SELECT ts, thread_ts, json_extract(raw,'$.user') AS user, json_extract(raw,'$.text') AS text
                    FROM messages WHERE channel_id=? AND deleted=0 AND ts_num>=?
                    AND json_extract(raw,'$.user')=? AND json_extract(raw,'$.bot_id') IS NULL
                    AND ({match}) ORDER BY ts_num""", (cid, since, owner))]

    def social_active(self, cid):
        with self._lock:
            return {r[0]: json.loads(r[1]) for r in self._db.execute(
                "SELECT root,detail FROM social_topics WHERE cid=? AND checked=rev AND verdict IN ('go','link','request')",
                (cid,))}

    def social_current(self, cid, root):
        with self._lock:
            entry = self._db.execute("SELECT detail FROM social_topics WHERE cid=? AND root=? AND checked=rev",
                                     (cid, root)).fetchone()
            return json.loads(entry[0]) if entry else None

    def social_candidates(self, cid, before, words):
        """Look up first-party posts for an explicitly requested screenshot, once per new file."""
        if not words:
            return []
        terms = [f"%{w}%" for w in words]
        with self._lock:
            return [tuple(r) for r in self._db.execute(
                """SELECT coalesce(nullif(thread_ts,''),ts),json_extract(raw,'$.text') AS text
                   FROM messages WHERE channel_id=? AND deleted=0 AND ts_num<=?
                   AND length(text)>35 AND (""" + " OR ".join("text LIKE ?" for _ in terms)+")",
                (cid, before, *terms))]

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- 消息

    def upsert(self, channel_id: str, messages: Iterable[Dict[str, Any]], in_history: bool) -> int:
        """写入 / 更新消息。in_history 只升不降：thread 里拉到的根消息不会把它从主消息流里拿掉。"""
        now = self._now()
        rows = []
        roots = []
        for m in messages:
            ts = str(m.get("ts") or "")
            if not ts:
                continue
            if in_history and (m.get("reply_count") or m.get("latest_reply")) and (m.get("thread_ts") or ts) == ts:
                roots.append((channel_id, ts, f"{m.get('reply_count', '')}:{m.get('latest_reply', '')}"))
            rows.append((channel_id, ts, _num(ts), m.get("thread_ts"), 1 if in_history else 0,
                         json.dumps(m, ensure_ascii=False), now))
        if not rows:
            return 0
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._upsert_rows(rows, roots)
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        self._notify_social(channel_id)
        return len(rows)

    def _upsert_rows(self, rows: list, roots: list) -> None:
        self._db.executemany(
            """INSERT INTO messages (channel_id, ts, ts_num, thread_ts, in_history, deleted, raw, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                   ON CONFLICT (channel_id, ts) DO UPDATE SET
                     thread_ts = excluded.thread_ts,
                     in_history = MAX(messages.in_history, excluded.in_history),
                     deleted = 0, raw = excluded.raw, updated_at = excluded.updated_at""",
            rows,
        )
        # 常规增量同步也能发现未关注线程。只有根帖回复数或最后回复变更才重新入队。
        if roots:
            self._db.executemany(
                """INSERT INTO slack_backfill(channel_id, thread_ts, signature) VALUES (?, ?, ?)
                   ON CONFLICT(channel_id, thread_ts) DO UPDATE SET
                       signature=excluded.signature, complete=0, due=0, cursor='', edge='', started=0,
                       touched=0, attempts=0
                   WHERE slack_backfill.signature!=excluded.signature""", roots,
            )

    def remove_from_history(self, channel_id: str, stamps: Iterable[str]) -> None:
        """A reply can disappear from the channel timeline yet still exist in its thread."""
        with self._lock:
            self._db.executemany(
                """UPDATE messages SET
                   in_history=0,
                   deleted=CASE WHEN COALESCE(thread_ts,'') IN ('',ts) THEN 1 ELSE deleted END
                   WHERE channel_id=? AND ts=? AND in_history=1""",
                [(channel_id, ts) for ts in stamps],
            )
        self._notify_social(channel_id)

    def mark_deleted(self, channel_id: str, ts_list: Iterable[str]) -> int:
        ts_list = list(ts_list)
        if not ts_list:
            return 0
        with self._lock:
            cur = self._db.executemany(
                "UPDATE messages SET deleted = 1, updated_at = ? WHERE channel_id = ? AND ts = ?",
                [(self._now(), channel_id, ts) for ts in ts_list],
            )
        self._notify_social(channel_id)
        return cur.rowcount

    def history(self, channel_id: str, before: Optional[str] = None, limit: Optional[int] = 50) -> List[Dict[str, Any]]:
        """主消息流，新→旧；before 不含本身。limit=None 表示本地有多少给多少。"""
        sql = "SELECT raw FROM messages WHERE channel_id = ? AND in_history = 1 AND deleted = 0"
        args: List[Any] = [channel_id]
        if before:
            sql += " AND ts_num < ?"
            args.append(_num(before))
        sql += " ORDER BY ts_num DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        with self._lock:
            return [json.loads(r["raw"]) for r in self._db.execute(sql, args)]

    def history_around(self, channel_id: str, ts: str, limit: int) -> List[Dict[str, Any]]:
        """A bounded window for an exact visible message, in the same order as history()."""
        with self._lock:
            found = self._db.execute(
                "SELECT raw FROM messages WHERE channel_id=? AND ts=? AND in_history=1 AND deleted=0",
                (channel_id, ts),
            ).fetchone()
            if not found:
                return []
            sql = "SELECT raw FROM messages WHERE channel_id=? AND in_history=1 AND deleted=0 AND ts_num "
            newer = self._db.execute(sql + "> ? ORDER BY ts_num ASC LIMIT ?",
                                     (channel_id, _num(ts), (limit - 1) // 2)).fetchall()
            older = self._db.execute(sql + "< ? ORDER BY ts_num DESC LIMIT ?",
                                     (channel_id, _num(ts), limit - len(newer) - 1)).fetchall()
            return [json.loads(r["raw"]) for r in [*reversed(newer), found, *older]]

    def history_since(self, channel_id: str, since: float) -> List[Dict[str, Any]]:
        """主消息流里 since 之后的（含已删除标记，供刷新比对用），新→旧。"""
        with self._lock:
            rows = self._db.execute(
                "SELECT ts FROM messages WHERE channel_id = ? AND in_history = 1 AND deleted = 0 AND ts_num >= ?",
                (channel_id, since),
            ).fetchall()
        return [{"ts": r["ts"]} for r in rows]

    def thread(self, channel_id: str, thread_ts: str) -> List[Dict[str, Any]]:
        """thread：根消息 + 回复，旧→新。"""
        with self._lock:
            rows = self._db.execute(
                """SELECT raw FROM (
                   SELECT raw,ts_num FROM messages WHERE channel_id=? AND deleted=0 AND ts=?
                   UNION ALL
                   SELECT raw,ts_num FROM messages WHERE channel_id=? AND deleted=0 AND thread_ts=? AND ts!=?
                   ) ORDER BY ts_num ASC""",
                (channel_id, thread_ts, channel_id, thread_ts, thread_ts),
            ).fetchall()
        return [json.loads(r["raw"]) for r in rows]

    def message(self, channel_id: str, ts: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._db.execute("SELECT raw FROM messages WHERE channel_id = ? AND ts = ? AND deleted = 0",
                                   (channel_id, ts)).fetchone()
        return json.loads(row["raw"]) if row else None

    def previous_message(self, channel_id: str, ts: str, *, seconds: int) -> Optional[Dict[str, Any]]:
        """Immediate visible predecessor in the main conversation, within a short time window."""
        with self._lock:
            row = self._db.execute(
                """SELECT raw FROM messages WHERE channel_id=? AND in_history=1 AND deleted=0
                   AND ts_num>=? AND ts_num<? ORDER BY ts_num DESC LIMIT 1""",
                (channel_id, float(ts) - seconds, float(ts)),
            ).fetchone()
        return json.loads(row["raw"]) if row else None

    def messages_in(self, channel_ids: Iterable[str], since: float, limit: int = 500) -> List[Dict[str, Any]]:
        """这些会话里 since 之后（不含）的消息（含 thread 回复），旧→新；每条带 channel_id。"""
        channel_ids = sorted(set(channel_ids))
        if not channel_ids:
            return []
        marks = ",".join("?" for _ in channel_ids)
        with self._lock:
            rows = self._db.execute(
                f"""SELECT channel_id, raw FROM messages WHERE deleted = 0 AND ts_num > ? AND channel_id IN ({marks})
                    ORDER BY ts_num DESC LIMIT ?""",
                (since, *channel_ids, limit),
            ).fetchall()
        return [{**json.loads(r["raw"]), "channel_id": r["channel_id"]} for r in reversed(rows)]

    def messages_containing(self, since: float, needles: Iterable[str], limit: int = 500) -> List[Dict[str, Any]]:
        """所有会话里 since 之后（不含）、原始 JSON 里含任一 needle 的消息，旧→新；每条带 channel_id。"""
        needles = [n for n in needles if n]
        if not needles:
            return []
        like = " OR ".join("instr(raw, ?) > 0" for _ in needles)
        with self._lock:
            rows = self._db.execute(
                f"""SELECT channel_id, raw FROM messages WHERE deleted = 0 AND ts_num > ? AND ({like})
                    ORDER BY ts_num DESC LIMIT ?""",
                (since, *needles, limit),
            ).fetchall()
        return [{**json.loads(r["raw"]), "channel_id": r["channel_id"]} for r in reversed(rows)]

    # -- 同步进度

    def conv_state(self, channel_id: str) -> Dict[str, Any]:
        with self._lock:
            row = self._db.execute("SELECT * FROM conv_state WHERE channel_id = ?", (channel_id,)).fetchone()
        if not row:
            return {"newest_ts": None, "oldest_ts": None, "complete": False, "refreshed_at": 0.0}
        return {"newest_ts": row["newest_ts"], "oldest_ts": row["oldest_ts"],
                "complete": bool(row["complete"]), "refreshed_at": row["refreshed_at"]}

    def set_conv_state(self, channel_id: str, **fields: Any) -> None:
        state = {**self.conv_state(channel_id), **fields}
        with self._lock:
            self._db.execute(
                """INSERT INTO conv_state (channel_id, newest_ts, oldest_ts, complete, refreshed_at) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (channel_id) DO UPDATE SET newest_ts = excluded.newest_ts, oldest_ts = excluded.oldest_ts,
                     complete = excluded.complete, refreshed_at = excluded.refreshed_at""",
                (channel_id, state["newest_ts"], state["oldest_ts"], 1 if state["complete"] else 0, state["refreshed_at"]),
            )

    def thread_state(self, channel_id: str, thread_ts: str) -> Dict[str, Any]:
        with self._lock:
            row = self._db.execute("SELECT * FROM thread_state WHERE channel_id = ? AND thread_ts = ?",
                                   (channel_id, thread_ts)).fetchone()
        if not row:
            return {"newest_ts": None, "fetched_at": 0.0, "full_at": 0.0}
        return {"newest_ts": row["newest_ts"], "fetched_at": row["fetched_at"], "full_at": row["full_at"]}

    def set_thread_state(self, channel_id: str, thread_ts: str, **fields: Any) -> None:
        state = {**self.thread_state(channel_id, thread_ts), **fields}
        with self._lock:
            self._db.execute(
                """INSERT INTO thread_state (channel_id, thread_ts, newest_ts, fetched_at, full_at) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (channel_id, thread_ts) DO UPDATE SET newest_ts = excluded.newest_ts,
                     fetched_at = excluded.fetched_at, full_at = excluded.full_at""",
                (channel_id, thread_ts, state["newest_ts"], state["fetched_at"], state["full_at"]),
            )

    # -- 翻译服务本地已读

    def read_position(self, channel_id: str, thread_ts: str = "") -> Optional[str]:
        with self._lock:
            row = self._db.execute("SELECT ts FROM read_state WHERE channel_id = ? AND thread_ts = ?",
                                   (channel_id, thread_ts)).fetchone()
        return row["ts"] if row else None

    def read_positions(self) -> Dict[tuple, str]:
        with self._lock:
            rows = self._db.execute("SELECT channel_id, thread_ts, ts FROM read_state").fetchall()
        return {(r["channel_id"], r["thread_ts"]): r["ts"] for r in rows}

    def mark_read(self, channel_id: str, ts: str, thread_ts: str = "") -> bool:
        """只往前推；返回是否真的推进了。"""
        current = self.read_position(channel_id, thread_ts)
        if current and _num(ts) <= _num(current):
            return False
        with self._lock:
            self._db.execute(
                """INSERT INTO read_state (channel_id, thread_ts, ts, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT (channel_id, thread_ts) DO UPDATE SET ts = excluded.ts, updated_at = excluded.updated_at""",
                (channel_id, thread_ts, ts, self._now()),
            )
        return True


    def bind_owner(self, team: str, user: str) -> bool:
        if not team or not user:
            return False
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO cache_owner VALUES (1, ?, ?)", (team, user))
            row = self._db.execute("SELECT team, user FROM cache_owner").fetchone()
            return tuple(row) == (team, user)

    # -- 历史及讨论串后台补齐。网络调用在事务、数据库锁之外。

    def queue_gap(self, channel: str, thread: str = "") -> None:
        with self._lock:
            self._db.execute(
                """INSERT INTO slack_backfill(channel_id, thread_ts, error) VALUES (?, ?, 'PARTIAL')
                   ON CONFLICT(channel_id, thread_ts) DO UPDATE SET complete=0, due=0,
                       error='PARTIAL', cursor='', edge='', started=0 WHERE complete=1 OR (started=0 AND attempts=0)""",
                (channel, thread),
            )

    def _covered(self, channel: str, thread: str, signature: str, since: float = 0) -> bool:
        """只数未删除的回复，根本身不能抵一条回复。调用方持有数据库锁。"""
        expected, latest = thread_requirements(signature)
        args = (latest, channel, thread, channel, thread)
        count, found, root = self._db.execute(
            """SELECT COUNT(*), MAX(ts=?),
                      EXISTS (SELECT 1 FROM messages WHERE channel_id=? AND ts=? AND deleted=0)
               FROM messages WHERE channel_id=? AND thread_ts=? AND ts!=thread_ts AND deleted=0"""
            + (" AND updated_at>=?" if since else ""), (*args, since) if since else args,
        ).fetchone()
        return bool(root and count >= max(expected, 1) and (not latest or found))

    def reconcile_thread(self, channel: str, thread: str) -> None:
        """增量接口可能只给根或最后几条。队列签名未变也要核对留下的本地回复。"""
        with self._lock:
            row = self._db.execute(
                "SELECT signature FROM slack_backfill WHERE channel_id=? AND thread_ts=? AND complete=1",
                (channel, thread),
            ).fetchone()
            if row:
                self._check_completed(channel, thread, row["signature"])

    def _check_completed(self, channel: str, thread: str, signature: str) -> None:
        if not self._covered(channel, thread, signature):
            self._db.execute(
                """UPDATE slack_backfill SET complete=0, error='LOCAL_GAP', due=0,
                       touched=0, started=0, cursor='', edge='', attempts=0
                   WHERE channel_id=? AND thread_ts=? AND signature=? AND complete=1""",
                (channel, thread, signature),
            )

    def audit_threads(self, channels: set, now: float) -> bool:
        """在线升级后从各会话较新的根帖开始核对，按主键翻页，避免扫描所有历史。"""
        if now < self._audit_due:
            return False
        if not self._audit_before:
            self._audit_before = dict.fromkeys(sorted(channels), "~")
        limit = max(1, 128 // max(1, len(self._audit_before)))
        for channel, before in list(self._audit_before.items())[:128]:
            if channel not in channels:
                del self._audit_before[channel]
                continue
            with self._lock:
                rows = self._db.execute(
                    """SELECT thread_ts, complete, signature FROM slack_backfill
                       WHERE channel_id=? AND thread_ts>'' AND thread_ts<? ORDER BY thread_ts DESC LIMIT ?""",
                    (channel, before, limit),
                ).fetchall()
                for row in rows:
                    if row["complete"]:
                        self._check_completed(channel, row["thread_ts"], row["signature"])
            if len(rows) < limit:
                del self._audit_before[channel]
            else:
                self._audit_before[channel] = rows[-1]["thread_ts"]
        if not self._audit_before:
            self._audit_due = now + 300
        return bool(self._audit_before)

    def known_channels(self) -> set:
        """只用过去实际同步过主消息的会话，不从搜索结果或提及记录扩大权限。"""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT channel_id FROM conv_state")}

    def seed_backfill(self) -> bool:
        """后台分批索引老库。是否允许读取仍由每轮授权清单决定。"""
        with self._lock:
            position = self._db.execute("SELECT position FROM slack_seed").fetchone()[0]
            if position < 0:
                return False
            rows = self._db.execute(
                """SELECT rowid, channel_id, ts, CASE WHEN in_history=1 AND deleted=0 THEN raw END AS raw
                   FROM messages WHERE rowid>? ORDER BY rowid LIMIT 500""", (position,),
            ).fetchall()
        roots = []
        for row in rows:
            if row["raw"]:
                msg = json.loads(row["raw"])
                if (msg.get("reply_count") or msg.get("latest_reply")) and (msg.get("thread_ts") or row["ts"]) == row["ts"]:
                    roots.append((row["channel_id"], row["ts"], f"{msg.get('reply_count', '')}:{msg.get('latest_reply', '')}"))
        more = len(rows) == 500
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.executemany(
                    "INSERT OR IGNORE INTO slack_backfill(channel_id, thread_ts, signature) VALUES (?, ?, ?)", roots,
                )
                self._db.execute("UPDATE slack_seed SET position=?", (rows[-1]["rowid"] if more else -1,))
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return more

    def claim_backfill(self, now: float) -> bool:
        # 同一缓存多个进程同时运行时只有一个能拿到本轮。进程崩溃后租约自动失效。
        with self._lock:
            return self._db.execute(
                "UPDATE slack_worker SET available=? WHERE id=1 AND available<=?", (now + 120, now)
            ).rowcount == 1

    def release_backfill(self, now: float, delay: float, error: str, success: bool) -> None:
        with self._lock:
            self._db.execute(
                """UPDATE slack_worker SET available=?, error=?,
                   last_sync=CASE WHEN ? THEN ? ELSE last_sync END,
                   failures=CASE WHEN ? THEN failures+1 ELSE 0 END,
                   prefer_thread=CASE WHEN ? THEN 1-prefer_thread ELSE prefer_thread END WHERE id=1""",
                (now + delay, error, success, now, bool(error), success),
            )

    def next_backfill(self, channels: set, now: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            previous = {r[0] for r in self._db.execute("SELECT channel_id FROM slack_scope")}
            if previous != channels:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    self._db.executemany("DELETE FROM slack_scope WHERE channel_id=?",
                                         ((c,) for c in previous - channels))
                    self._db.executemany("INSERT OR IGNORE INTO slack_scope VALUES (?)",
                                         ((c,) for c in channels - previous))
                    self._db.executemany("INSERT OR IGNORE INTO slack_backfill(channel_id) VALUES (?)",
                                         ((c,) for c in channels - previous))
                    self._db.execute("COMMIT")
                except Exception:
                    self._db.execute("ROLLBACK")
                    raise
            # 每个会话通过索引取一个候选，再从中选择最久未调度的会话。
            prefer = self._db.execute("SELECT prefer_thread FROM slack_worker").fetchone()[0]
            for threads in (prefer, not prefer):
                if threads:
                    row = self._next_thread(now)
                else:
                    row = self._db.execute(
                        """SELECT b.* FROM slack_scope s CROSS JOIN slack_backfill b
                           WHERE b.channel_id=s.channel_id AND b.thread_ts='' AND b.due<=?
                           ORDER BY b.touched, b.channel_id LIMIT 1""", (now,),
                    ).fetchone()
                if row:
                    return dict(row)
            return None

    def _next_thread(self, now: float) -> Optional[sqlite3.Row]:
        # 长串优先续页以免游标过期。旧串定期核查排在未完成的任务之后。
        row = self._db.execute(
            """SELECT b.* FROM slack_scope s CROSS JOIN slack_backfill b
               WHERE b.rowid=(SELECT q.rowid FROM slack_backfill q INDEXED BY idx_slack_pending
                  WHERE q.channel_id=s.channel_id AND q.thread_ts!='' AND q.complete=0 AND q.due<=?
                  ORDER BY (q.cursor!='') DESC, q.touched, q.thread_ts DESC LIMIT 1)
               ORDER BY b.touched, b.thread_ts DESC LIMIT 1""", (now,),
        ).fetchone()
        if row:
            return row
        return self._db.execute(
            """SELECT b.* FROM slack_scope s CROSS JOIN slack_backfill b
               WHERE b.rowid=(SELECT q.rowid FROM slack_backfill q INDEXED BY idx_slack_progress
                  WHERE q.channel_id=s.channel_id AND q.thread_ts!='' AND q.complete=1 AND q.due<=?
                  ORDER BY q.due LIMIT 1)
               ORDER BY b.due LIMIT 1""", (now,),
        ).fetchone()

    def save_backfill(self, job: Dict[str, Any], now: float, delay: float, *,
                      cursor: str = "", edge: str = "", error: str = "", done: bool = False) -> None:
        with self._lock:
            self._db.execute(
                """UPDATE slack_backfill SET cursor=?, edge=?, started=?, touched=?, complete=?, due=?,
                       error=?, attempts=? WHERE channel_id=? AND thread_ts=? AND signature=?""",
                (cursor, edge, job["started"] if cursor or edge else 0, now, done, now + delay,
                 "" if done else error or job["error"], 0 if done else job["attempts"] + int(bool(error)),
                 job["channel_id"], job["thread_ts"], job["signature"]),
            )

    def merge_history(self, channel: str, stamps: list, complete: bool) -> None:
        newest = max(stamps, key=float, default="0")
        oldest = min(stamps, key=float, default=None)
        with self._lock:
            self._db.execute(
                """INSERT INTO conv_state(channel_id, newest_ts, oldest_ts, complete)
                   VALUES (?, ?, ?, ?) ON CONFLICT(channel_id) DO UPDATE SET
                   newest_ts=CASE WHEN newest_ts IS NULL OR CAST(newest_ts AS REAL)<CAST(excluded.newest_ts AS REAL)
                                  THEN excluded.newest_ts ELSE newest_ts END,
                   oldest_ts=CASE WHEN oldest_ts IS NULL OR CAST(oldest_ts AS REAL)>CAST(excluded.oldest_ts AS REAL)
                                  THEN excluded.oldest_ts ELSE oldest_ts END,
                   complete=MAX(complete, excluded.complete)""", (channel, newest, oldest, complete),
            )

    def finish_thread(self, job: dict, now: float, edge: str) -> bool:
        channel, thread = job["channel_id"], job["thread_ts"]
        # 页内消息 upsert 时都会刷新 updated_at。只在整个版本走到末页后才清理旧回复。
        with self._lock:
            if not self._covered(channel, thread, job["signature"], job["started"]):
                return False
            self._db.execute(
                """UPDATE messages SET deleted=1, updated_at=?
                   WHERE channel_id=? AND thread_ts=? AND ts!=? AND updated_at<? AND deleted=0
                     AND EXISTS (SELECT 1 FROM slack_backfill WHERE channel_id=? AND thread_ts=? AND signature=?)""",
                (now, channel, thread, thread, job["started"], channel, thread, job["signature"]),
            )
        self._notify_social(channel)
        self.set_thread_state(channel, thread, newest_ts=edge, fetched_at=now, full_at=now)
        return True

    def backfill_summary(self) -> Dict[str, Any]:
        with self._lock:
            status = dict(self._db.execute("SELECT * FROM slack_worker").fetchone())
            rows = self._db.execute(
                """SELECT COUNT(*) AS conversations, COUNT(*) FILTER (WHERE complete) AS history_complete
                   FROM slack_scope s CROSS JOIN slack_backfill b WHERE b.channel_id=s.channel_id AND thread_ts=''"""
            ).fetchone()
            threads = self._db.execute(
                """SELECT COUNT(*) AS threads, COUNT(*) FILTER (WHERE complete) AS threads_complete
                   FROM slack_scope s CROSS JOIN slack_backfill b INDEXED BY idx_slack_progress
                   WHERE b.channel_id=s.channel_id AND b.thread_ts!=''"""
            ).fetchone()
            gaps = self._db.execute(
                """SELECT COUNT(*) FROM slack_backfill b INDEXED BY idx_slack_gaps WHERE error!='' AND
                   (EXISTS (SELECT 1 FROM slack_scope s WHERE s.channel_id=b.channel_id)
                    OR NOT EXISTS (SELECT 1 FROM slack_scope))"""
            ).fetchone()[0]
        return {**status, **rows, **threads, "gaps": gaps}

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            msgs = self._db.execute("SELECT COUNT(*) FROM messages WHERE deleted = 0").fetchone()[0]
            convs = self._db.execute("SELECT COUNT(*) FROM conv_state").fetchone()[0]
        size = sum(p.stat().st_size for p in self.path.parent.glob(self.path.name + "*") if p.is_file())
        return {"messages": msgs, "conversations": convs, "db_bytes": size}
