"""Incremental social desk. Discovery is local. Only released work reaches the existing producer."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from urllib.parse import urlencode

from src.core.file_utils import write_json_atomic
from src.services import proof_state, review_actions, social_intake as gate
from src.services.post_drafts import sent_view, slack_draft_id
from src.services.slack_inbox import TS_RE

log = logging.getLogger(__name__)


def read(path):
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def screen_text(inbox, folder, c, raw, fid):
    """OCR only images attached to an actual repost request. No arbitrary URLs from messages."""
    msg = next(m for m in raw if any(f["id"] == fid for f in gate.files(m)))
    key = gate.digest([c, fid, [(f.get("updated"), f.get("size")) for f in gate.files(msg)]])
    cache = folder / "ocr" / (key + ".json")
    if cache.exists():
        return read(cache)["text"]
    tools = folder / "tools" / "usr"
    exe = tools / "bin/tesseract"
    env = {"OMP_THREAD_LIMIT": "1", "PATH": os.defpath}
    if exe.is_file():
        env.update(
            LD_LIBRARY_PATH=str(tools / "lib/x86_64-linux-gnu"),
            TESSDATA_PREFIX=str(tools / "share/tesseract-ocr/5/tessdata"),
        )
    else:
        exe = shutil.which("tesseract")
    if not exe:
        return ""
    norm = inbox.normalize_message(c, msg)
    if not any(f["id"] == fid and f["is_image"] for f in norm["files"]):
        return ""
    path, _, _ = inbox.file(fid)
    parsed = subprocess.run(
        [str(exe), str(path), "stdout", "--psm", "6", "-l", "eng+chi_sim"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=18,
        check=True,
    )
    text = parsed.stdout.decode("utf-8", "replace")[:7000]
    cache.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    write_json_atomic(cache, {"text": text}, indent=None)
    return text


def bind_screens(inbox, folder, c, raw, decision):
    """A single late message can re-open multiple older sources, never the stale parent draft."""
    for fid in decision.get("screens", []):
        try:
            txt = screen_text(inbox, folder, c, raw, fid)
            # Screenshots often end with a second, unrelated link preview. Keep
            # subject words from the first lines even if the footer has longer words.
            lead = [
                w
                for w in re.findall(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,6}", txt.lower())
                if w
                not in {
                    "semianalysis",
                    "post",
                    "this",
                    "with",
                    "that",
                    "from",
                    "were",
                    "have",
                    "what",
                    "they",
                }
            ]
            words = list(dict.fromkeys(lead))[:14]
            target = gate.match_image(txt, inbox.db.social_candidates(c, decision["request"] + 300, words))
            if target and target != raw[0]["ts"]:
                decision["refs"].append([c, target])
        except Exception as exc:
            log.warning("Social image not matched (%s)", type(exc).__name__)


def inspect(inbox, folder, c, t, owner, config):
    raw = inbox.db.thread(c, t)
    if not raw or raw[0]["ts"] != t:
        return {"state": "missing"}
    decision = gate.evaluate(raw, owner, config)
    if decision["state"] == "link" and decision.get("screens"):
        bind_screens(inbox, folder, c, raw, decision)
    # Pre-reviewed historical material is bound to its exact evidence. Never apply it to an edit.
    note = config.get("reviewed", {}).get(t, {})
    if (
        note
        and decision.get("signature") == note.get("signature")
        and decision["state"] not in ("gap", "hold", "sent")
    ):
        decision.update(
            {
                k: note[k]
                for k in ("state", "platform", "direct", "why", "parts", "asset", "refs", "backfill")
                if k in note
            }
        )
    if decision["state"] in ("noise", "wait", "context") and not decision.get("parts"):
        return {"state": decision["state"]}
    return decision


def approved(db, c):
    entries = db.social_active(c)
    picks = {t: r for t, r in entries.items() if r["state"] == "go"}
    for parent, request in sorted(entries.items(), key=lambda p: p[1].get("request", 0)):
        if request["state"] != "link":
            continue
        for cid, root in request["refs"]:
            if cid != c or root == parent or not TS_RE.fullmatch(root):
                continue
            source = db.social_current(c, root)
            if (
                not source
                or source["state"] not in ("go", "wait", "preview", "context")
                or not source.get("parts")
            ):
                continue
            if max(source.get("preview", 0), source.get("receipt", 0)) >= request["request"]:
                continue
            picks[root] = dict(
                source,
                state="go",
                direct=True,
                via=parent,
                viaSignature=request["signature"],
                request=request["request"],
                platform=request["platform"],
                why="收到新的转发要求，已匹配原稿"
                if not source.get("preview")
                else "已有编辑预览，新请求已合并，按平台复核",
            )
    # The same official post appearing in two threads is one job, with explicit requests first.
    seen = set()
    for root, item in sorted(picks.items(), key=lambda p: (not p[1]["direct"], -p[1]["request"], p[0])):
        post = item.get("official")
        if post and post in seen:
            continue
        seen.add(post)
        yield root, item


def latest(db, row):
    current = db.social_current(row["cid"], row["ts"])
    if not current or current.get("signature") != row["social"]["signature"]:
        return False
    if parent := row["social"].get("via"):
        request = db.social_current(row["cid"], parent)
        return bool(
            request
            and request.get("signature") == row["social"]["viaSignature"]
            and request["state"] == "link"
        )
    return current["state"] == "go"


def messages(desk, row):
    c, t = row["cid"], row["ts"]
    info = row.get("social", {})
    raw = desk.inbox.db.thread(c, t)
    result = []
    for m in raw:
        msg = desk.inbox.normalize_message(c, m)
        msg["is_source"] = msg["ts"] in info.get("parts", [])
        msg["after_extraction"] = msg["ts"] in row.get("changed_parts", [])
        result.append(msg)
    return result


def _park(desk, key, note):
    with desk.lock:
        r = desk.rows.get(key)
        if not r or r["state"] in ("done", "ignored") or r.get("parked") == note:
            return
        desk._save(r, blocked=True, parked=note, stop=note, reason=note, progress="后台跟进中")


def asset_url(file):
    """Slack permalinks keep large media in Slack and enforce its own access controls."""
    url = file.get("permalink") or ""
    fid = re.escape(file["id"])
    pattern = rf"https://(?:[a-zA-Z0-9-]+\.)+slack\.com/files/[A-Z0-9]+/{fid}(?:/[^/?#\\\s]+)?"
    return url if re.fullmatch(pattern, url) else ""


def _admit(desk, allowed, c, t, info, folder, doc):
    key = gate.digest([c, t])
    with desk.lock:
        old = desk.rows.get(key, {})
    if old.get("state") == "ignored":
        return
    if old.get("social") == info and not old.get("parked"):
        return
    prepared = read(folder / "prepared" / (t + ".json"))
    if prepared.get("signature") != info["signature"]:
        prepared = {}
    source = prepared.get("source", "")
    original = (doc.get("state") or {}).get("originalText") or ""
    prior = old.get("social", {})
    # A repeated approval or a cross-platform request can reuse an unchanged final text.
    same = prior.get("material") == info["material"]
    before = prior.get("fragments", {})
    changed = [s for s, h in info["fragments"].items() if before.get(s) != h]
    if prior:
        # A deleted source must not be reintroduced through the old draft.
        original = "" if before.keys() - info["fragments"].keys() else old.get("source", "")
    reuse = same or bool(
        not prior
        and old.get("body")
        and old.get("state") == "ready"
        and not old.get("blocked")
        and (not source or source == old["source"])
    )
    renewed = info["request"] > (old.get("copied_at") or 0)
    if old.get("state") == "done" and not renewed and (same or not prior):
        return
    raw = desk.inbox.db.thread(c, t)
    if not raw or raw[0]["ts"] != t:
        return
    msg = desk.inbox.normalize_message(c, raw[0])
    permalink = ""
    if fid := info.get("asset"):
        for m in raw:
            if file := next((f for f in gate.files(m) if f["id"] == fid), None):
                desk.inbox.normalize_message(c, m)
                permalink = asset_url(file)
                break
    why = info["platform"] + " · " + info["why"]
    updated = max(info["request"], info["evidence"], float(t))
    fields = dict(
        id=key,
        cid=c,
        ts=t,
        slack_url="/slack?" + urlencode(dict(tc=c, t=t)),
        draft_id=doc.get("id", ""),
        who=msg.get("user_name", ""),
        channel=allowed[c].lstrip("#"),
        updated=updated,
        direct=info["direct"],
        due=0,
        brief=why,
        social=info,
        assetUrl=permalink,
        fingerprint=gate.digest([c, t, info]),
        blocked=False,
        parked="",
        skip=False,
        stop="",
    )
    with desk.lock:
        if desk.rows.get(key, {}) != old:
            return
        if reuse:
            if old["state"] == "done" and renewed:
                fields.update(state="ready", copied_at=None, reason=why)
            if old.get("parked"):
                fields.update(reason=why, progress="已恢复")
            desk._save(old, **fields)
            return
        manual = bool(old.get("manual") or old.get("hasRevision") or old.get("revision"))
        if old.get("copied_at") and old.get("body"):
            fields["previousCopy"] = {k: old[k] for k in ("copied_at", "body", "title", "source")}
        fields["changed_parts"] = changed if prior else []
        title = (
            (old.get("title") if manual else None)
            or prepared.get("title")
            or old.get("title")
            or msg["text"][:48]
            or "待提取标题"
        )
        fields.update(
            **review_actions.EDIT_DEFAULTS,
            **proof_state.RESET,
            source=source or original,
            body=old.get("body", "") if manual else "",
            title=title,
            kind="文章" if len(source or original) >= 4000 else "帖子",
            auto_title=title,
            base_title=prepared.get("title", ""),
            initial="",
            extract=not source,
            recheck=False,
            manual=manual,
            copied_at=None,
            failed=False,
            attempts=0,
            checks=[],
            warnings=[],
            source_warnings=[],
            suggestion="",
            stages=[],
            state="working",
            progress="核对原文",
            reason=why,
        )
        if manual:
            for k in ("revision", "beforeRevision", "revisionNote"):
                fields[k] = old.get(k, fields[k])
        elif prepared:
            for k in (
                "stages",
                "checks",
                "title",
                "body",
                "beforeProof",
                "proof",
                "editor",
                "assessed",
                "progress",
                "state",
                "source_warnings",
                "warnings",
                "suggestion",
                "reason",
            ):
                if k in prepared:
                    fields[k] = prepared[k]
        desk._save(old, **fields)


def explicit_requests(db, channels, me, requested, since):
    """Outside editorial channels, only act on actual requests, never a task assigned to another bot."""
    active = set()
    for c in channels:
        for t, rev in db.social_changes(c, limit=-1, mode="explicit"):
            raw = db.thread(c, t) if TS_RE.fullmatch(t) else []
            verdict = {"state": "noise"}
            for msg in raw:
                text = msg.get("text") or ""
                tags = re.findall(r"<@([A-Z0-9]+)(?:\|[^>]+)?>", text)
                if msg.get("user") == me or (tags and me not in tags):
                    continue
                if gate.HOLD.search(text) or gate.FUTURE.search(text):
                    verdict = {"state": "wait"}
                elif requested(text) and (me in tags or c.startswith("D") or gate.CN.search(text)):
                    verdict = {"state": "request", "at": float(msg["ts"])}
            db.social_checked(c, t, rev, verdict)
        active.update(
            (c, t)
            for t, item in db.social_active(c).items()
            if item["state"] == "request" and item["at"] > since
        )
    return active


def scan(desk, allowed, channels, skipped, busy, *, mentions, proactive):
    """Only source changes enter the classifier. Human pauses and skips never need a model."""
    db = desk.inbox.db
    folder = desk.path / "social"
    rules = read(folder / "policy.json")
    me = desk.inbox.auth()["user_id"]
    for c in channels:
        config = rules.get(c, {})
        for t, rev in db.social_changes(c, limit=-1, mode="social:" + gate.digest([me, config])):
            if not TS_RE.fullmatch(t):
                db.social_checked(c, t, rev, {"state": "missing"})
                continue
            try:
                result = inspect(desk.inbox, folder, c, t, me, config)
                db.social_checked(c, t, rev, result)
            except Exception as exc:
                log.warning("Social evidence unavailable (%s)", type(exc).__name__)
        selected = dict(approved(db, c))
        with desk.lock:
            prior = {r["ts"]: r for r in desk.rows.values() if r["cid"] == c}
        for t, old in prior.items():
            if t not in selected:
                status = (db.social_current(c, t) or {}).get("state")
                reasons = {
                    "preview": "已有编辑预览，等待新要求",
                    "hold": "讨论要求暂缓，等待更新",
                    "sent": "已有中文发布记录",
                    "context": "仅作选题参考",
                    "noise": "仅作讨论参考",
                }
                _park(desk, old["id"], reasons.get(status, "等正式发布或补齐素材"))
        for t, item in selected.items():
            if busy and busy(c, t):
                continue
            key = gate.digest([c, t])
            doc = desk.drafts.get(slack_draft_id(c, t)) or {}
            with desk.ws.lock:
                paused = any(
                    [c, t] in p["threads"] and p["hold"] for p in desk.ws.data["projects"].values()
                )
            if (
                paused
                or f"{c}:{t}" in skipped
                or sent_view(doc)["sent"]
                or doc.get("status") in ("completed", "done")
            ):
                _park(desk, key, "已暂停、已处理或手动跳过")
                continue
            if not (mentions if item["direct"] else proactive):
                continue
            _admit(desk, allowed, c, t, item, folder, doc)
