"""One persistent, private review per Slack conversation/thread. No delivery side effects."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from threading import RLock
from urllib.parse import urlencode

from src.core.file_utils import write_json_atomic
from src.services import leaf_inbox as triage, proof_state, review_types, social_feed, social_intake
from src.services import review_actions as actions, review_delivery
from src.services.review_actions import Conflict, require as _require
from src.services.post_drafts import current_translation, sent_view, slack_draft_id
from src.services.slack_inbox import TS_RE, article_links

log = logging.getLogger(__name__)
ACTIVE = 7 * 86400
REQUEST = re.compile(
    r"(?:请|需要|帮忙|麻烦|帮我|帮着|能否|可以|帮).{0,12}(?:翻译|翻成|译成|中文版)|"
    r"翻译[成到为：:]|译成中文|翻成中文|(?:^|\s)翻译一下|"
    r"(?:^\s*(?:<@\w+>\s*)*|\b(?:please |can you |could you |let['’]s |need (?:a |to )?|pls |kindly ))translate\b|"
    r"\b(?:translation (?:needed|requested)|(?:post|publish|repost) (?:this )?in (?:chinese|mandarin))", re.I
)
NEGATED = re.compile(r"(?:不(?:要|用|必|需要)|无需|别|取消|暂停)翻译|\b(?:don't|don’t|do not|never|stop|no need to) translat", re.I)
CORRECTION = re.compile(r"勘误|改一下|重译|重新翻译|改正|请改|以此为准|\b(?:typo|fix|instead|should read|correction|use this)\b", re.I)
SUMMARY = (
    "id", "version", "title", "kind", "channel", "who", "updated", "state", "reason", "progress",
    "manual", "copied_at", "slack_url", "draft_id", "blocked", "failed",
)
DETAIL = ("source", "body", "stages", "checks", "warnings", "suggestion")


def _time(m):
    edit = m.get("edited")
    return float((edit.get("ts") if isinstance(edit, dict) else None) or m["ts"])


def _important(m):
    text = m["text"]
    return bool(triage.EDIT.search(text) or CORRECTION.search(text) or REQUEST.search(text)
                or len(text.strip()) >= 120 or m["files"])


def _requested(text):
    return REQUEST.search(text) and not NEGATED.search(text)


def _draft(doc):
    state = doc.get("state") or {}
    source = (state.get("originalText") or "").strip()
    body = current_translation(state).strip()
    titles = state.get("generatedTitles") or []
    title = state.get("selectedTitle") or (titles[0] if titles else "")
    versions = [v for v in state.get("versions", []) if v.get("content")]
    manual = bool(body and (len(versions) > 1 or not doc.get("auto", True)
                           or versions and versions[-1].get("type") != "translation"))
    return source, body, title, manual, versions


def _summary(r):
    summary = {k: r[k] for k in SUMMARY} | actions.fields(r) | {
        "proof": proof_state.public(r), "chars": len(r["body"]), "postedAt": float(r["ts"]), "warnings": r["warnings"],
        "hasSuggestion": bool(r["suggestion"]), "hasSource": bool(r["source"]), "extract": r["extract"],
        "privateMessage": r["cid"].startswith("D"),
    }
    if s := r.get("social"):
        if s.get("completeOnly"):
            summary.update(completeOnly=True, historyOnly=bool(s.get("historyOnly")), shelved=bool(r.get("shelved")),
                           missingFiles=s.get("missingFiles", 0), excerpt=" ".join(r["body"].split())[:112])
        elif s.get("priority") and not r.get("blocked"):
            remaining = s["validUntil"] - time.time()
            score = min(100, s["priority"] + (5 if remaining <= 86400 else 0))
            label = "即将到期" if remaining <= 86400 else "点名优先" if s.get("direct") else "优先审核" if score >= 90 else "推荐"
            summary.update(priority=score, validUntil=s["validUntil"], priorityLabel=label)
        elif s.get("historyRank") and not r.get("blocked"):
            rank = s["historyRank"]
            summary.update(historyPriority=rank, priorityLabel="优先补发" if rank >= 90 else "推荐补发" if rank >= 80 else "备选")
        origin = [s.get("viaCid",r["cid"]),s["via"]] if s.get("via") else s.get("origin")
        summary.update(platform=s["platform"], selection=s["why"], backfill=s.get("backfill",False),
                       topic=s.get("topic") or review_types.social_topic(r["title"], r["source"]),
                       asset=s.get("asset",""), assetUrl=r.get("assetUrl",""), requestUrl="/slack?"+urlencode(
                           dict(tc=origin[0], t=origin[1])) if origin else "")
    return summary


def _context(messages):
    return [dict(who=m["user_name"], time=float(m["ts"]),
                 text=m["text"] or "、".join(f["name"] for f in m["files"])) for m in messages]


def _brief(doc, messages):
    ext = doc.get("extraction") or {}
    for key in ("instruction", "note"):
        text = (ext.get(key) or "").strip()
        if text and ext.get("has_post") is not False:
            return text[:200]
    for m in reversed(messages):
        if not m["is_me"] and REQUEST.search(m["text"]):
            return m["text"].splitlines()[0][:160]
    return "核对中文终稿，确认后复制正文或连同标题一起复制。"


class Desk:
    def __init__(self, path, inbox, drafts, ws, guard=None, *, automatic_proof=False, complete_only=False):
        self.automatic_proof = automatic_proof
        self.complete_only = complete_only
        self.path, self.inbox, self.drafts, self.ws = path, inbox, drafts, ws
        self.guard = guard
        self.lock = RLock()
        self.rows = {}
        self.post_cache = {}
        self._task_types = {}
        self.followup_cache = {}
        self.followup_snapshot = None
        self.social_channels = set()
        self.history_jobs = {}
        self.signal_cache = {}
        self.referrals = set()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        for file in path.glob("*.json"):
            row = json.loads(file.read_text(encoding="utf-8"))
            if row["id"] == file.stem == triage.digest([row["cid"], row["ts"]]):
                self.rows[file.stem] = row

    def _save(self, row, *, bump=True, **fields):
        new = dict(row, **fields)
        if self.automatic_proof:
            if prepared := proof_state.plan(new):
                new.update(prepared)
                bump = True
        new["version"] = str(int(row.get("version", "0")) + int(bump))
        review_delivery.remember(self, row, new)
        write_json_atomic(self.path / (new["id"] + ".json"), new, indent=None)
        self.rows[new["id"]] = new
        return new

    def _row(self, key, allowed):
        row = self.rows[key]
        if row["cid"] not in allowed:
            raise KeyError(key)
        return row

    def _typed_summary(self, row):
        summary = _summary(row)
        if row.get("social", {}).get("asset") or row.get("social", {}).get("videoIds"):
            return dict(summary, taskType="视频配文")
        if row.get("deliveryPack") and row.get("social"):
            pack = review_delivery._pack(row)
            if pack and pack["kind"] == "pictures" and pack.get("sets"):
                return dict(summary, taskType="图文帖")
        stamp = (row.get("fingerprint"), row["kind"])
        with self.lock:
            cached = self._task_types.get(row["id"])
        if cached and cached[0] == stamp:
            label = cached[1]
        else:
            # Read only the authorized local thread, once per changed source. No writes or new versions.
            try:
                raw = self.inbox.db.thread(row["cid"], row["ts"])
                messages = raw if raw and raw[0].get("ts") == row["ts"] else []
                label = review_types.classify(row["kind"], messages)
            except Exception as exc:
                log.warning("Review type unavailable (%s)", type(exc).__name__)
                label = row["kind"]
            else:
                with self.lock:
                    self._task_types[row["id"]] = (stamp, label)
        if label in ("文字帖", "图文帖") and "imageIds" in row.get("social", {}):
            label = "图文帖" if row["social"]["imageIds"] else "文字帖"
        if label == "内部提醒":
            summary.update(platform="Slack 内部", selection="查看催稿名单，确认是否涉及你", topic="")
        return dict(summary, taskType=label)

    def items(self, allowed):
        now = time.time()
        with self.lock:
            visible = [r for r in self.rows.values() if r["cid"] in allowed
                       and r.get("parked") != "内部讨论，无需翻译为帖子"]
        return sorted(map(self._typed_summary, visible), key=lambda r: actions.priority(r, now))

    def pending(self, allowed):
        # The worker needs priority, never presentation metadata or database lookups.
        now = time.time()
        with self.lock:
            rows = [_summary(r) for r in self.rows.values()
                    if r["cid"] in allowed and r["state"] == "working" and not r["blocked"]]
        return [r["id"] for r in sorted(rows, key=lambda r: actions.priority(r, now))]

    def _paused(self, c, t, messages):
        # A manual release on the original workbench only clears the notices it covered.
        with self.ws.lock:
            linked = [p for p in self.ws.data["projects"].values() if [c, t] in p["threads"]]
            if any(p["hold"] for p in linked):
                return True
            cleared = max((e["at"] for p in linked for e in p.get("history", []) if e.get("resume")), default=0)
        return any(float(m["ts"]) > cleared and (triage.blocked(m) or NEGATED.search(m["text"]))
                   for m in messages)

    def scan(self, allowed, *, discover=True, skipped=(), busy=None, repost=(), select_social=False, proactive=True):
        if select_social:
            self.social_channels = set(allowed).intersection(repost)
            social_feed.scan(self, allowed, self.social_channels, skipped, busy,
                             mentions=discover, proactive=proactive)
            review_delivery.sync(self, allowed)
            allowed = {k:v for k,v in allowed.items() if k not in self.social_channels}
            if not allowed:
                return
        candidates = set()
        index = self.drafts.slack_index()
        for key, item in index.items():
            c, t = key.split(":", 1)
            if not (item["sent"] or item["sent_auto"] or item.get("no_post")):
                candidates.add((c, t))
        if discover and select_social:
            candidates.update(social_feed.explicit_requests(
                self.inbox.db, set(allowed) - self.referrals, self.inbox.auth()["user_id"], _requested, time.time() - ACTIVE))
        elif discover:
            # All visible conversations, including direct messages. Do not send arbitrary chat to a model.
            me = self.inbox.auth()["user_id"]
            for m in self.inbox.db.messages_in(allowed, time.time() - ACTIVE, limit=-1):
                c, t = m["channel_id"], m.get("thread_ts") or m["ts"]
                if m.get("user") == me or not TS_RE.fullmatch(t):
                    continue
                info = index.get(f"{c}:{t}", {})
                text = m.get("text") or ""
                if not (_requested(text) or (info.get("no_post") and f"<@{me}" in text and "/p/" in text)):
                    continue
                if info.get("sent") or info.get("sent_auto"):
                    continue
                # Allow for the settling interval when running the legacy scanner separately.
                if not info and (c in repost or f"<@{me}" in text) and time.time() - float(m["ts"]) < 1200:
                    continue
                candidates.add((c, t))
        with self.lock:
            candidates.update((r["cid"], r["ts"]) for r in self.rows.values()
                              if not r.get("social") and (r["state"] not in ("ignored", "done") or r["updated"] > time.time() - ACTIVE))
        for c, t in sorted(candidates):
            if c not in allowed or (busy and busy(c, t)):
                continue
            try:
                self._sync(c, t, allowed, skipped=f"{c}:{t}" in skipped)
            except Exception as exc:
                log.warning("Review input unavailable (%s)", type(exc).__name__)

    def _sync(self, c, t, allowed, skipped=None):
        if skipped is None and self.guard:
            skipped = self.guard(c, t)
        key = triage.digest([c, t])
        previous = self.rows.get(key)
        if previous and (c in self.social_channels or previous.get("social") or previous.get("parked")):
            if (previous.get("blocked") or previous["state"] == "ignored" or
                    (previous["state"] == "done" and not (previous.get("social") or {}).get("completeOnly"))):
                return previous, social_feed.messages(self, previous)
            _require(not skipped and previous.get("social") and previous["social"].get("viaCid",c) in allowed
                     and social_feed.latest(self.inbox.db,previous))
            if previous["social"].get("completeOnly"):
                review_delivery.sync(self, allowed, key)
                previous = self._row(key, allowed)
            return previous, social_feed.messages(self, previous)
        doc = self.drafts.get(slack_draft_id(c, t)) or {}
        ext = doc.get("extraction") or {}
        raw = self.inbox.db.thread(c, t)
        if self.complete_only and not previous and not doc and (self.path / "followups" / "sources.json").is_file():
            from src.services.review_followups import separate_request

            if separate_request(raw, c, self.inbox.auth()):
                return None, []
        msgs = [self.inbox.normalize_message(c, m) for m in raw]
        for m, original in zip(msgs, raw):
            m["is_source"] = m["ts"] in (ext.get("message_ts") or [])
            m["after_extraction"] = _time(original) > float(ext.get("extracted_at") or 0)
        source, body, title, manual, versions = _draft(doc)
        stamp = triage.digest([source, body, title, manual])
        sigs = {m["ts"]: triage.signature([m]) for m in msgs}
        missing = not msgs or msgs[0]["ts"] != t
        gap = missing or (raw[0].get("reply_count") or 0) > len(msgs) - 1
        paused = self._paused(c, t, msgs)
        sent = sent_view(doc)["sent"] or doc.get("status") in ("done", "completed")
        with self.lock:
            old = self.rows.get(key, {})
            if skipped is None:
                skipped = old.get("skip", False)
            if not old and (sent or skipped or missing or sent_view(doc)["sent_auto"]):
                return None, msgs
            stop = ("原帖已不可见" if missing else "旧稿已删除" if old.get("draft_id") and not doc else
                    "原稿已处理或跳过" if sent or skipped else
                    "原讨论要求暂停或取消，请核对后在旧工作台解除暂停" if paused else
                    "正在补齐讨论串，收到完整回复后自动继续" if gap else "")
            fingerprint = triage.digest([sigs, stamp, stop, allowed[c], ext.get("has_post")])
            if old.get("fingerprint") == fingerprint and old.get("validation") == 2 and "direct" in old:
                return old, msgs
            if not old and not doc and not any(_requested(m["text"]) for m in msgs):
                return None, msgs
            # A new correction, revision or removed source invalidates the generated suggestion.
            prev = old.get("sigs")
            if prev is None:
                edit = any(_time(m) > float(ext.get("extracted_at") or time.time()) and m.get("edited")
                           for m in raw)
                changed = edit or any(float(m["ts"]) > float(ext.get("latest_ts") or time.time())
                                      and _important(m) for m in msgs)
                changed = changed or bool(set(ext.get("message_ts") or []) - sigs.keys())
            else:
                changed = bool(prev.keys() - sigs.keys()) or any(
                    sigs[m["ts"]] != prev.get(m["ts"]) and (m["ts"] in prev or _important(m)) for m in msgs)
            updated = max([_time(m) for m in raw] + [doc.get("created_at") or 0])
            meta = dict(id=key, cid=c, ts=t, channel=allowed[c].lstrip("#"), brief=_brief(doc, msgs), validation=2,
                        direct=any(m.get("mentions_me_direct") for m in msgs), due=actions.deadline(doc),
                        who=msgs[0]["user_name"] if msgs else "", updated=updated, sigs=sigs, stamp=stamp,
                        draft_id=doc.get("id") or old.get("draft_id", ""), slack_url="/slack?" + urlencode(dict(tc=c, t=t)),
                        fingerprint=fingerprint, blocked=bool(stop), stop=stop, skip=skipped)
            if old and old["stamp"] == stamp and not changed and old.get("stop") == stop:
                if (old["state"] == "check" and not old["blocked"] and not old["failed"]
                        and not old.get("revision") and not old.get("revising")):
                    from src.services import review_editor, review_source

                    if (old["extract"] and old["source"] and any("无法确认更正" in w for w in old["warnings"])
                            and ("direct" not in old or (old.get("validation") != 2
                                 and any(review_source.availability_note(m) for m in msgs)))):
                        return self._save(old, **meta, state="working", progress="核对更正依据"), msgs
                    # Reconsider only verifiable formatting changes, never override a factual finding.
                    if (old.get("validation") != 2 and old.get("editor") and not old["editor"]["findings"]
                            and not old["source_warnings"] and not old["manual"] and not old["suggestion"]
                            and len(old["stages"]) == 4
                            and review_editor._equivalent(old["source"], old["body"], old["warnings"])):
                        meta.update(actions.EDITOR_DEFAULTS)
                return self._save(old, bump=False, **meta), msgs
            preserve = bool(old.get("body") and (old["manual"] or old["copied_at"] or changed))
            previous = old["body"] if preserve else body
            custom = bool(preserve or manual)
            edited = bool(changed or old.get("recheck") or (old and old["stamp"] != stamp))
            draft_source = source
            if old and (not source or old["stamp"] == stamp) and old["source"]:
                source = old["source"]
            # The legacy post translator truncated long input. Never reuse a partial translation.
            long = len(source) > 10000 or any(len(m["text"]) > 4000 for m in msgs)
            extract = bool(not source or changed or long or old.get("extract"))
            initial = body if not long and not manual and source == draft_source else ""
            full = [v["content"] for v in versions if v.get("type") in ("translation", "optimization")][:4]
            reuse = bool(manual and not extract and not preserve)
            title = title or (old.get("title") if old else "")
            kind = "文章" if len(source) >= 4000 else "短讯" if len(source) <= 140 and source else "帖子"
            if not source and article_links(msgs):
                kind = "文章"
            meta.update(**actions.EDIT_DEFAULTS, **proof_state.RESET, source=source, kind=kind, initial=initial, extract=extract, recheck=edited,
                        title=old["title"] if preserve else (title or ""), base_title=title or "",
                        manual=custom, copied_at=old.get("copied_at"), body=previous, failed=False, attempts=0,
                        checks=[], warnings=[], source_warnings=[], suggestion="", auto_title=title or "",
                        stages=full if reuse else ([initial] if initial and not extract else []),
                        state="working", reason="讨论有更新，正在重新核对" if edited else "自动翻译并润色",
                        progress="核对原文" if extract else "润色中" if initial else "初译中")
            if not meta["title"]:
                meta["title"] = (source or (msgs[0]["text"] if msgs else "")).strip()[:48] or "待提取原文"
            if manual and preserve and not extract and old["stamp"] != stamp and previous != body:
                warning = "旧工作台的译文已变化，已保留你的手改，请对照新版本。"
                meta.update(state="check", reason=warning, progress="版本有更新", suggestion=body,
                            stages=full, warnings=[warning])
            elif reuse:
                meta.update(state="ready", reason="保留原有编辑版本", progress="已有译稿",
                            checks=["已保留旧工作台选中的译稿"])
            if stop:
                meta.update(state="check", warnings=[stop], reason=stop, progress="已暂停")
            if old.get("state") == "ignored":
                meta.update(state="ignored", reason="已收起")
            return self._save(old, **meta), msgs

    def _apply(self, r, cmd):
        _require(cmd["version"] == r["version"])
        op, state = cmd["op"], r["state"]
        request = proof_state.request(r, op)
        if request is not None:
            return self._save(r, **request)
        if op in actions.EDIT_OPS:
            changes = actions.edit_changes(r, cmd)
            if op in ("accept_revision", "undo_revision"):
                changes.update(deskEditedAt=time.time(), deliveryOrigin="工作台保存稿")
            if op == "accept_revision" and proof_state.status(r):
                changes.update(proof_state.reset_by_user())
                changes.update(state="ready", reason="已采用改稿", warnings=[], suggestion="")
            return self._save(r, **changes)
        _require(not r.get("revising") and not r.get("revision"))
        if op == "ignore":
            if state == "ready" and r.get("social", {}).get("completeOnly") and not r["blocked"]:
                return self._save(r, state="ignored", reason="暂不发", shelved=True)
            return self._save(r, **proof_state.RESET, state="ignored", reason="已收起")
        if op == "edit":
            body = cmd.get("body", r["body"]).strip()
            _require((state in ("check", "ready") or
                      state == "done" and r.get("social", {}).get("completeOnly") and not r["blocked"]) and body)
            changes = actions.EDIT_DEFAULTS | proof_state.reset_by_user()
            if state == "done":
                changes.update(state="ready", copied_at=None, previousCopy={k: r[k] for k in ("copied_at", "body", "title", "source")})
            if proof_state.status(r) == "decision" and not r["blocked"]:
                changes.update(state="ready", warnings=[], suggestion="")
            return self._save(r, **changes,
                              deskEditedAt=time.time(), deliveryOrigin="工作台手改稿", formattingNote="",
                              title=cmd.get("title", r["title"]).strip(), body=body, manual=True, failed=False,
                              reason="已保存手改" if changes.get("state", state) == "ready" else r["reason"])
        _require(not r["blocked"])
        if op == "copy":
            _require(state == "ready" and r["body"].strip())
            social = r.get("social") or {}
            _require(not (social.get("completeOnly") and (social.get("missingFiles") or r.get("suggestion"))))
            return self._save(r, state="done", copied_at=time.time(), reason="已确认并复制")
        if op == "reopen":
            _require(state == "done")
            return self._save(r, state="ready", copied_at=None, reason="已放回待审核")
        if op == "resolve":
            _require(state == "check" and r["body"].strip() and not r["failed"])
            return self._save(r, **proof_state.reset_by_user(), state="ready", reason="已人工核对", warnings=[], recheck=False,
                              suggestion="", progress="已核对")
        if op == "retry":
            _require(state == "ignored" or state == "check" and (r["failed"] or not r["body"]))
            if state == "ignored" and r.get("shelved"):
                _require(social_feed.latest(self.inbox.db, r))
                return self._save(r, state="ready", reason="已恢复原稿", shelved=False)
            return self._save(r, **actions.EDIT_DEFAULTS, **proof_state.RESET, state="working", attempts=0, failed=False, retry_at=0,
                              reason="重新制作译稿", progress="排队中", warnings=[])
        if op in ("adopt", "restore"):
            _require(state in ("ready", "check") and not r["failed"])
            _require(r["suggestion"] if op == "adopt" else r["stages"])
            return self._save(r, **(actions.EDIT_DEFAULTS | proof_state.reset_by_user()), body=r["suggestion"] if op == "adopt" else r["stages"][-1],
                              title=r["auto_title"] or r["title"], manual=False, suggestion="")
        raise Conflict("该操作已不可用")

    def detail(self, key, allowed, command=None):
        r = self._row(key, allowed)
        _, msgs = self._sync(r["cid"], r["ts"], allowed)
        with self.lock:
            r = self._row(key, allowed)
            if command:
                r = self._apply(r, command)
            old = r.get("beforeProof")
        from src.services.review_materials import materials

        return self._typed_summary(r) | {k: r[k] for k in DETAIL} | {
            **({"delivery": review_delivery.info(r, review_delivery.screens(self, r), detail=True),
                "previousEdition": r.get("previousEdition")} if (r.get("social") or {}).get("completeOnly") else {}),
            "materials": materials(r, msgs),
            "beforeProof": {k: old[k] for k in ("body", "title")} if old else None,
            "thread": _context(msgs), "reason": r["brief"], "revision": r.get("revision"),
        }

    def _advance(self, r, **changes):
        with self.lock:
            _require(self.rows[r["id"]]["version"] == r["version"])
            return self._save(self.rows[r["id"]], **changes)

    def proof_queue(self, allowed):
        # Migrate existing unresolved drafts once, then resume persisted jobs after restarts.
        pending = []
        with self.lock:
            for row in list(self.rows.values()):
                if row["cid"] not in allowed:
                    continue
                if changes := proof_state.plan(row):
                    row = self._save(row, **changes)
                if proof_state.due(row, time.time()):
                    pending.append(row)
        return [r["id"] for r in sorted(pending, key=lambda r: (r["state"] != "check", -r["updated"]))]

    async def proof_pass(self, key, allowed, model):
        row = self._row(key, allowed)
        r, messages = await asyncio.to_thread(self._sync, row["cid"], row["ts"], allowed)
        if not proof_state.due(r, time.time()):
            return
        try:
            changes = await model(r, messages)
        except Exception as exc:
            log.warning("Proofreading incomplete (%s)", type(exc).__name__)
            changes = proof_state.failure(r, time.time(), retryable=social_intake.transient(exc))
        try:
            current, _ = await asyncio.to_thread(self._sync, row["cid"], row["ts"], allowed)
            if current["fingerprint"] != r["fingerprint"] or current["version"] != r["version"]:
                return
            await asyncio.to_thread(self._advance, r, **changes)
        except Conflict:
            pass

    def editor_queue(self, allowed, *, rewrite):
        with self.lock:
            candidates = [r for r in self.rows.values()
                          if r["cid"] in allowed and actions.eligible(r, rewrite)]
            if rewrite:
                candidates.sort(key=lambda r: r["requestedAt"])
            else:
                candidates.sort(key=lambda r: (r["state"] != "check", -r["updated"]))
            return [r["id"] for r in candidates]

    async def edit_pass(self, key, allowed, model, *, rewrite):
        row = self._row(key, allowed)
        r, messages = await asyncio.to_thread(self._sync, row["cid"], row["ts"], allowed)
        if not actions.eligible(r, rewrite):
            return
        data = dict(source=r["source"], body=r["suggestion"] or r["body"],
                    title=r["title"], messages=_context(messages))
        try:
            if rewrite:
                proposal = await model(**data, instruction=r["revisionRequest"])
                if not proposal["body"].strip():
                    raise ValueError("Empty revision")
                changes = dict(revising=False, revision=proposal)
            else:
                result = await model(**data, brief=r["brief"], warnings=r["warnings"])
                changes = actions.assessment(r, result)
        except Exception as exc:
            log.warning("Editorial suggestion unavailable (%s)", type(exc).__name__)
            if rewrite:
                changes = dict(revising=False, revisionError="这次改稿未完成，已保留原稿。请稍后再试。")
            else:
                attempts = r.get("editorAttempts", 0) + 1
                changes = dict(nextAssessment=time.time() + 90 * attempts, editorAttempts=attempts)
        try:
            await asyncio.to_thread(self._sync, r["cid"], r["ts"], allowed)
            await asyncio.to_thread(self._advance, r, bump=rewrite or "state" in changes, **changes)
        except Conflict:
            # A cancellation, human edit or correction supersedes this model result.
            pass

    async def process(self, key, allowed, extract, produce):
        row = self._row(key, allowed)
        r, messages = await asyncio.to_thread(self._sync, row["cid"], row["ts"], allowed)
        if r["state"] != "working" or r["blocked"]:
            return

        async def save(**changes):
            nonlocal r
            r = await asyncio.to_thread(self._advance, r, **changes)

        async def checkpoint(stages):
            await save(stages=stages, progress=f"已完成 {len(stages)}/4")

        try:
            if r["extract"]:
                result = await extract(messages, r["source"])
                source = result["source"].strip()
                warnings = result["warnings"]
                # An unrelated edit in the discussion can leave the actual source intact.
                verified = (source == r["source"] and not warnings and any(m["is_source"] for m in messages)
                            and not any(m["is_source"] and m["after_extraction"] for m in messages))
                if verified and r["manual"] and r["body"]:
                    await asyncio.to_thread(self._sync, r["cid"], r["ts"], allowed)
                    await save(extract=False, recheck=False, state="ready", progress="已核对原文",
                               reason="原文未变，保留现有编辑版本", warnings=[], checks=["已保留手改版本"])
                    return
                if not source:
                    reason = warnings[0] if warnings else "未找到可确认的原文，请查看原讨论"
                    await save(state="check", reason=reason, warnings=warnings or [reason], progress="待核对")
                    return
                same = source == r["source"]
                await save(source=source, extract=False, kind=result["kind"], warnings=warnings, source_warnings=warnings,
                           recheck=r["recheck"] and not verified,
                           stages=[r["initial"]] if same and r["initial"] else [],
                           base_title=r["base_title"] if same else "", progress="原文已确认")
            output = await produce(r["source"], stages=r["stages"], title=r["base_title"], checkpoint=checkpoint)
            # Re-read the local thread before accepting a slow completion, including on restart.
            await asyncio.to_thread(self._sync, r["cid"], r["ts"], allowed)
            body = output["stages"][-1]
            keep = bool(r["manual"] and r["body"])
            warnings = r["source_warnings"] + output["warnings"]
            if r["recheck"]:
                warnings = ["原帖或版本有更新，请对照讨论核对最新表述。"] + warnings
            if keep and not warnings and (merged := review_delivery.merge_paragraphs(r, body)):
                await save(**proof_state.reset_by_user(), **merged, state="ready", progress="已保留手改",
                           reason=merged["formattingNote"], suggestion="", warnings=[], checks=output["checks"],
                           stages=output["stages"], auto_title=output["title"], attempts=0, failed=False, recheck=False)
                return
            if keep and r["body"] != body:
                warnings.insert(0, "已保留之前的译文，请比较新建议稿。")
            await save(state="check" if warnings else "ready", progress="已完成 4/4",
                       reason=warnings[0] if warnings else "已完成初译和三轮润色",
                       warnings=warnings, checks=output["checks"], stages=output["stages"],
                       title=r["title"] if keep else output["title"], auto_title=output["title"],
                       body=r["body"] if keep else body, suggestion=body if keep and body != r["body"] else "",
                       attempts=0, failed=False, recheck=False)
        except Conflict:
            return
        except Exception as exc:
            log.warning("Review generation interrupted (%s)", type(exc).__name__)
            attempts = r["attempts"] + 1
            reason = "自动处理未完成，已保留进度"
            try:
                recover = bool(r.get("social") and not r["manual"] and social_intake.transient(exc))
                delay = social_intake.backoff(attempts) if recover else 60 * attempts
                await save(state="check", progress="稍后重试" if attempts < 3 or recover else "可重试",
                           reason=reason, failed=True, attempts=attempts, retry_at=time.time() + delay,
                           recoverSocial=recover,
                           warnings=[reason])
            except Conflict:
                pass

    def retry_due(self, allowed):
        with self.lock:
            for r in list(self.rows.values()):
                if (r["cid"] in allowed and r["state"] == "check" and r["failed"] and not r["manual"]
                        and not r["blocked"] and (r["attempts"] < 3 or r.get("recoverSocial"))
                        and time.time() >= r["retry_at"]):
                    self._save(r, state="working", failed=False, progress="继续处理", warnings=[])
