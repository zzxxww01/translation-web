"""Incremental social desk. Discovery is local. Only released work reaches the existing producer."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from urllib.parse import urlencode

from src.core.file_utils import write_json_atomic
from src.services import (
    proof_state,
    review_actions,
    social_archive,
    social_complete,
    social_editor,
    social_evidence,
    social_intake as gate,
    social_reports,
)
from src.services.post_drafts import sent_view, slack_draft_id
from src.services.slack_inbox import TS_RE

log = logging.getLogger(__name__)


def read(path):
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def screen_text(inbox, folder, c, raw, fid):
    """Read authenticated Slack attachments for repost requests and the owner's distribution screenshots."""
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


def bind_screens(inbox, folder, c, raw, decision, origin=None):
    """A single late message can re-open multiple older sources, never the stale parent draft."""
    for fid in decision.get("screens", []):
        try:
            txt = screen_text(inbox, folder, origin or c, raw, fid)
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


def inspect(inbox, folder, c, t, owner, config, profile=None):
    raw = inbox.db.thread(c, t)
    if not raw or raw[0]["ts"] != t:
        return {"state": "missing"}
    decision = gate.evaluate(raw, owner, config)
    if decision["state"] == "link" and decision.get("screens"):
        bind_screens(inbox, folder, c, raw, decision)
    # Pre-reviewed historical material is bound to its exact evidence. Never apply it to an edit.
    profile = profile or {}
    note = profile.get("reviewed", {}).get(t) or config.get("reviewed", {}).get(t, {})
    if (
        note
        and decision.get("signature") == note.get("signature")
        and decision["state"] not in ("gap", "hold", "sent", "preview")
    ):
        decision.update(
            {
                k: note[k]
                for k in (
                    "state",
                    "platform",
                    "direct",
                    "why",
                    "parts",
                    "asset",
                    "refs",
                    "backfill",
                    "origin",
                )
                if k in note
            }
        )
    elif profile.get("since"):
        job = social_editor.proposal(raw, decision, owner, config, since=profile["since"])
        if job:
            return social_editor.restore_approval(folder, c, owner, job, raw)
    if decision["state"] in ("noise", "wait", "context") and not decision.get("parts"):
        return {"state": decision["state"]}
    return decision


def valid_origin(db, origin, request):
    requirement = request.get("requires")
    if not requirement:
        return True
    root, ts, sig = requirement
    parent = db.message(origin, ts)
    return bool(
        parent
        and db.social_current(origin, root)
        and sig == gate.digest([parent.get("text"), [f["id"] for f in gate.files(parent)]])
    )


def approved(db, c, sources=()):
    entries = db.social_active(c)
    picks = {t: r for t, r in entries.items() if r["state"] == "go"}
    requests = [(c, t, r) for t, r in entries.items()]
    requests.extend(
        (source, t, r)
        for source in sources
        for t, r in db.social_active(source).items()
        if r["state"] == "link"
    )
    for origin, parent, request in sorted(requests, key=lambda p: p[2].get("request", 0)):
        if request["state"] != "link" or not valid_origin(db, origin, request):
            continue
        for cid, root in request["refs"]:
            if cid != c or (origin == c and root == parent) or not TS_RE.fullmatch(root):
                continue
            source = db.social_current(c, root)
            if (
                not source
                or source["state"] not in ("go", "wait", "preview", "context")
                or not source.get("parts")
            ):
                continue
            if source.get("completeOnly") and not request.get("completeOnly"):
                continue
            if max(source.get("preview", 0), source.get("receipt", 0)) >= request["request"]:
                continue
            picks[root] = dict(
                source,
                state="go",
                direct=True,
                via=parent,
                viaCid=origin,
                viaSignature=request["signature"],
                request=request["request"],
                platform=request["platform"],
                why="收到新的转发要求，已匹配原稿"
                if not source.get("preview")
                else "已有编辑预览，新请求已合并，按平台复核",
            )
            if source.get("completeOnly"):
                picks[root].update(historyOnly=False, why="Slack 请求已关联完整原稿")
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
        request = db.social_current(row["social"].get("viaCid", row["cid"]), parent)
        return bool(
            request
            and request.get("signature") == row["social"]["viaSignature"]
            and request["state"] == "link"
            and valid_origin(db, row["social"].get("viaCid", row["cid"]), request)
        )
    return current["state"] == "go"


def messages(desk, row):
    c, t = row["cid"], row["ts"]
    info = row.get("social", {})
    raw = desk.inbox.db.thread(c, t)
    result = []
    for m in raw:
        msg = desk.inbox.normalize_message(c, m)
        if m["ts"] == info.get("card"):
            from src.services.slack_inbox import parse_slack_text, segments_to_plain

            card = social_editor.official_card(m)
            msg["segments"] = parse_slack_text(card, desk.inbox.user_name)
            msg["text"] = segments_to_plain(msg["segments"])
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
    if "screensByOwner" in info:
        info = {k: v for k, v in info.items() if k != "screensByOwner"}
    key = gate.digest([c, t])
    with desk.lock:
        old = desk.rows.get(key, {})
    if old.get("state") == "ignored":
        return
    if old.get("social") == info and not old.get("parked"):
        return
    prepared = {} if info.get("completeOnly") else read(folder / "prepared" / (t + ".json"))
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
    amended = info.get("amendments", {}) != prior.get("amendments", {})
    if info.get("savedSource") and not amended and old.get("body") and old.get("source"):
        reuse = True
    visual = bool(prior.get("mediaStamp") and prior["mediaStamp"] != info.get("mediaStamp"))
    renewed = info["request"] > (old.get("copied_at") or 0) or visual
    if old.get("state") == "done" and not renewed and (same or not prior):
        return
    raw = desk.inbox.db.thread(c, t)
    if not raw or raw[0]["ts"] != t:
        return
    curated = old.get("curatedSource") or old.get("source") if info.get("savedSource") else ""
    relink = info.get("boundToReplies") and (old.get("extract") or (prior.get("boundToReplies") and changed))
    if relink:
        source = social_complete.source(desk.inbox, c, raw, info)
        if not source:
            return
        curated = source
        reuse = True
    if info.get("completeOnly") and not reuse:
        if curated:
            from src.services.social_changes import apply

            source = apply(curated, info.get("amendments", {}))
        else:
            source = social_complete.source(desk.inbox, c, raw, info)
        if not source:
            return
        if old.get("body") and source == old.get("source"):
            reuse = True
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
        draft_id=(old.get("postEdition") or {}).get("id", doc.get("id", "")),
        who=msg.get("user_name", ""),
        channel=allowed[c].lstrip("#"),
        updated=updated,
        direct=info["direct"],
        due=0,
        brief=why,
        social=info,
        curatedSource=curated,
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
        if info.get("completeOnly") and source and source != old.get("source"):
            from src.services.review_delivery import literal_change

            if patch := literal_change(old, source):
                fields.update(proof_state.reset_by_user())
                fields.update(title=patch[0], body=patch[1], state="ready", copied_at=None, source=source,
                              extract=False, warnings=[], changed_parts=changed,
                              reason="已按 Slack 更正链接或数字", progress="正文已更新",
                              formattingNote="已同步原文中的链接或数字，其他内容未变")
                desk._save(old, **fields)
                return
        if reuse:
            if info.get("savedSource") and not old.get("proof") and old.get("body"):
                fields.update(proofSkip=True)
            if info.get("completeOnly") and not prior.get("mediaStamp") and old.get("body"):
                from src.services.review_proof import _restore_links

                fixed = _restore_links(old["source"], old["body"])
                legacy = (old.get("warnings") or [""])[0].startswith(
                    "原讨论要求暂停或取消，请核对后在旧工作台"
                )
                if (
                    old["state"] != "done"
                    and not old.get("revision")
                    and not old.get("suggestion")
                    and (legacy or fixed != old["body"] or proof_state.status(old) == "error")
                ):
                    # Let the normal two-pass editor repair and verify, including an undoable hand edit.
                    fields.update(proof_state.RESET)
                    fields.update(reason=why)
                    if legacy:
                        fields.update(warnings=[])
            if relink and old.get("body") and not old.get("revision"):
                fields.update(proof_state.RESET)
                fields.update(
                    source=source,
                    extract=False,
                    changed_parts=changed,
                    reason="已重新关联 Slack 最新正文",
                    progress="重新校对终稿",
                    warnings=[],
                    source_warnings=[],
                )
                if old.get("state") == "done":
                    renewed = True
            if old["state"] == "done" and renewed:
                fields["previousCopy"] = {k: old[k] for k in ("copied_at", "body", "title", "source")}
                fields.update(state="ready", copied_at=None, reason=why)
            if visual:
                fields.update(progress="素材已更新", reason="已同步 Slack 最新素材")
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


def sync_referrals(inbox, folder, source, c, me, rules, since):
    db = inbox.db
    for t, rev in db.social_changes(source, limit=-1, mode="referrals:" + c):
        raw = db.thread(source, t)
        result = None
        if (
            raw
            and raw[0]["ts"] == t
            and float(raw[-1]["ts"]) >= since
            and not gate.incomplete(raw)
        ):
            result = social_editor.referral(raw, me, rules, c)
            if (
                not result
                and len(raw) == 1
                and raw[0].get("user") == me
                and social_editor.ACCEPT.search(raw[0].get("text") or "")
            ):
                # Flat channel messages can contain the acceptance separately. Do not
                # infer a target when more than one recent request could match.
                prev = db.messages_in([source], float(t) - 86400, limit=-1)
                choices = [
                    m
                    for m in prev
                    if float(m["ts"]) < float(t)
                    and m.get("user") != me
                    and (gate.PERMALINK.search(m.get("text") or "") or gate.files(m))
                    and (
                        f"<@{me}" in (m.get("text") or "")
                        or any(
                            a.casefold() in (m.get("text") or "").casefold()
                            for a in rules.get("aliases", [])
                            if a
                        )
                    )
                ]
                if len(choices) == 1:
                    parent = choices[0]
                    evidence = [m for m in prev if float(parent["ts"]) <= float(m["ts"]) <= float(t)]
                    if not any(
                        gate.HOLD.search(m.get("text") or "") or gate.RECEIPT.search(m.get("text") or "")
                        for m in evidence
                    ):
                        result = social_editor.referral([parent, raw[0]], me, rules, c)
                        if result:
                            raw = [parent, raw[0]]
                            result["requires"] = [
                                parent.get("thread_ts") or parent["ts"],
                                parent["ts"],
                                gate.digest([parent.get("text"), [f["id"] for f in gate.files(parent)]]),
                            ]
            if result and result.get("screens"):
                bind_screens(inbox, folder, c, raw, result, origin=source)
            if not result:
                # A named assignment can include its own source in a Chinese
                # channel. Never treat every post in these channels as editorial.
                d = gate.evaluate(raw, me, rules)
                if d.get("direct") and d.get("parts") and not d.get("refs"):
                    result = social_editor.proposal(raw, d, me, rules, since=since)
                    if result:
                        result = social_editor.restore_approval(folder, source, me, result, raw)
        db.social_checked(source, t, rev, result or {"state": "noise"})


def scan(desk, allowed, channels, skipped, busy, *, mentions, proactive):
    """The workbench assembles Slack sources locally. Legacy desks may opt into editorial selection."""
    db = desk.inbox.db
    folder = desk.path / "social"
    rules = read(folder / "policy.json")
    profiles = read(folder / "editor.json")
    ages = {} if desk.complete_only else read(folder / "retention.json")
    reports = social_reports.ledger(folder, allowed) if ages else []
    jobs = {}
    now = time.time()
    desk.referrals = set()
    me = desk.inbox.auth()["user_id"]
    for c in channels:
        config = rules.get(c, {})
        profile = profiles.get(c, {})
        sources = (set(profile.get("channels", ())) & allowed.keys()) - channels
        desk.referrals.update(sources)
        if desk.complete_only:
            social_complete.scan(desk, allowed, c, sources, folder, me, config, profile.get("since", 0))
            for cid in (c, *sorted(sources)):
                reconcile(desk, allowed, cid, sources if cid == c else (), folder, skipped, busy,
                          mentions, proactive if cid == c else False, None)
            continue
        policy = ages.get(c, {})
        continuous = bool(policy.get("since"))
        rules_for_scan = dict(config, continuous=True) if continuous else config
        for source in sources:
            sync_referrals(desk.inbox, folder, source, c, me, rules_for_scan, profile["since"])
        if profile.get("reviewed"):
            db.seed_topics(c, {profile["batch"]: list(profile["reviewed"])})
        for t, rev in db.social_changes(c, limit=-1, mode="social:" + gate.digest([me, config])):
            if not TS_RE.fullmatch(t):
                db.social_checked(c, t, rev, {"state": "missing"})
                continue
            try:
                result = inspect(desk.inbox, folder, c, t, me, rules_for_scan, profile)
                db.social_checked(c, t, rev, result)
            except Exception as exc:
                log.warning("Social evidence unavailable (%s)", type(exc).__name__)
        monitor = None
        if continuous:
            public = {c} | sources
            scope = public | (set(policy.get("reports", [])) & allowed.keys())
            monitor = social_evidence.refresh(
                desk.inbox, folder, c, public, scope, me, config, policy, now, screen_text, desk.signal_cache
            )
        retention = (policy, reports, jobs, now, monitor)
        reconcile(desk, allowed, c, sources, folder, skipped, busy, mentions, proactive, retention)
        for source in sources:
            reconcile(desk, allowed, source, (), folder, skipped, busy, mentions, False, retention)
    desk.history_jobs = jobs


def reconcile(desk, allowed, c, sources, folder, skipped, busy, mentions, proactive, retention):
    db = desk.inbox.db
    selected = {t: item for t, item in approved(db, c, sources) if not desk.complete_only or item.get("completeOnly")}
    with desk.lock:
        prior = {r["ts"]: r for r in desk.rows.values() if r["cid"] == c}
    for t, old in prior.items():
        if t not in selected:
            current = db.social_current(c, t) or {}
            status = current.get("state")
            reasons = {
                "preview": "已有编辑预览，等待新要求",
                "hold": "讨论要求暂缓，等待更新",
                "sent": "已有中文发布记录",
                "context": "仅作选题参考",
                "noise": "仅作讨论参考",
            }
            note = reasons.get(status, "等正式发布或补齐素材")
            if desk.complete_only:
                note = "等待 Slack 同步完整讨论串" if status == "gap" else "等待补齐 Slack 原稿"
                if current.get("documentChanged"):
                    note = "Slack 原文附件已变动，旧稿已保留，等待核对新附件"
                if current.get("repostLinks"):
                    note = "只收到转发链接，等待可翻译的正文"
                if status == "noise":
                    note = "内部讨论，无需翻译为帖子"
            _park(desk, old["id"], note)
    for t, item in selected.items():
        if busy and busy(c, t):
            continue
        key = gate.digest([c, t])
        doc = desk.drafts.get(slack_draft_id(c, t)) or {}
        with desk.ws.lock:
            # A legacy Slack keyword alert belongs to its project. Respect manual pauses and skips.
            paused = any([c, t] in p["threads"] and p["hold"] and not (
                desk.complete_only and isinstance(p["hold"], dict) and "flag" in p["hold"]
            ) for p in desk.ws.data["projects"].values())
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
        old = prior.get(t, {})
        previous = old.get("social") or {}
        changed = (desk.complete_only and previous.get("completeOnly") and (
            previous.get("material") != item.get("material") or
            (previous.get("mediaStamp") and previous["mediaStamp"] != item.get("mediaStamp"))))
        if old.get("state") == "ignored" or (not changed and
            old.get("state") == "done" and item.get("request", 0) <= (old.get("copied_at") or 0)
        ):
            continue
        if desk.complete_only:
            _admit(desk, allowed, c, t, item, folder, doc)
            continue
        policy, reports, jobs, now, monitor = retention
        verdict = social_archive.consider(
            jobs, folder, c, t, item, old, policy, reports, now, monitor=monitor
        )
        if verdict:
            if verdict["action"] != "keep":
                _park(desk, key, verdict["reason"])
                continue
            if monitor:
                item = dict(item, priority=verdict["rank"], validUntil=verdict["until"],
                            why=verdict["reason"], backfill=bool(item.get("backfill")))
            else:
                item = dict(item, backfill=True, historyRank=verdict["rank"], why=verdict["reason"])
        elif item.get("backfill") and policy:
            item = dict(item, backfill=False)
        _admit(desk, allowed, c, t, item, folder, doc)
