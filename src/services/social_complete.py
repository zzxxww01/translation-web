"""Local Slack source assembly. No publishing judgement, model call or date-based removal."""

from __future__ import annotations

import logging
import re

from src.services import social_changes as delta, social_editor, social_intake as gate
from src.services.slack_inbox import TS_RE

log = logging.getLogger(__name__)
LABEL = re.compile(
    r"^\s*\*{0,2}(?:(?:final|updated|revised|new)\s+)?(?:tweet|post|caption|copy|thread|poast|正文|文案|定稿|修订稿|最新文案)\s*[:：]\**\s*",
    re.I,
)
NUMBER = re.compile(r"^\s*[*（(]*\s*(\d{1,2})\s*/\s*(\d{1,2})(?=$|[\s.:：）)*-])")
CHAT = re.compile(
    r"^(?:thanks?\b|thank you\b|looks good\b|sounds good\b|please (?:post|share|repost|translate)\b|(?:will|can|could|should) (?:you|we|u)\b|(?:i(?:'ll| will)? )?(?:will post|posted (?:on|to)|scheduled for)\b|收到|谢谢|麻烦|请转发|请翻译)",
    re.I,
)
PENDING = re.compile(
    r"\b(?:copy|text|caption|body|post|thread|chart|image|graphics?|video|assets?)\s*(?:(?:is|are)\s+)?(?:coming soon|to come|to follow|pending|tbd|not ready)\b|待补(?:充|齐)|文案稍后|(?:图表|正文|附件)待定",
    re.I,
)
TRUNCATED = re.compile(r"(?:…|\.\.\.|[（(]待续[)）])\s*$")
PLACEHOLDER = re.compile(r"\[(?:insert |add )?(?:image|link|chart|text|copy|tbd|待补|链接)\]", re.I)


_PART = r"[（(]?(\d{1,2})[ \t]*/[ \t]*(\d{1,2})[)）]?"
END_NUMBER = re.compile(r"(?:(?<!\S)|(?=[（(]))" + _PART + r"\s*$")
# An operator's scheduling line can end in the same digits as a numbered post.
SCHEDULE = re.compile(
    r"^(?:(?:this |the )?(?:post|repost|tweet|thread) (?:is )?)?"
    r"(?:go(?:es|ing) (?:out|live)|scheduled|will post)(?: on| for)? "
    r"(?:0?[1-9]|1[012])/(?:0?[1-9]|[12]\d|3[01])[.!]?$", re.I,
)
APPEND = re.compile(
    r"^(?:>|&gt;)[ \t]*(?:<!subteam\^[^>\n]+>[ \t]*)?([^\r\n]+)\s*\n\s*"
    r"(?:let['’]?s |please )?(?:also )?(?:add|append|include) this (?:line|sentence)"
    r"(?: (?:into|to|in) (?:the )?(?:post|tweet|copy))?(?:[,!.\s]+(?:thanks|thank you))?[.!]*$", re.I,
)
OPEN_NUMBER = re.compile(r"^\s*(\d{1,2})/\s+")
REPLACEMENT = re.compile(
    r"^\s*\**(?:(?:revised|updated|final|new)\s+(?:tweet|post|caption|copy|thread)|定稿|修订稿|最新文案)\s*[:：]",
    re.I,
)
META = re.compile(
    r"^(?:hey\b|hi (?:guys|team)|idk\b|not sure\b|i (?:think|wonder|enjoy|meant|would|changed|agree|disagree)\b|"
    r"yes\b|no\b|if not\b|bro\b|don['’]?t (?:want|post)\b|(?:please|pls|plz) (?:post|share)|"
    r"(?:q?rt|qt)\s*$|(?:we|i) (?:should|can|will) (?:post|share)\b)|"
    r"\b(?:poa?st\s*(?:\d+|for)|posts for|post this|post it|how does this sound|"
    r"voice acting|voice clone|our brand|do you want|what ratio|sound like me)\b",
    re.I,
)
HINT = re.compile(r"(?:\b(?:thread|poa?st|caption|qrt|tweet)\b|:thread:|<!subteam|正文|文案)", re.I)


def _no_comma(text):
    # Ignore a prose comma before a space only. Preserve amounts, URLs and identifiers.
    return " ".join(re.sub(r",(?=\s)", "", text).split())


def _relay(raw, owner):
    """Only a numbered series posted by one app under a human-authored thread header."""
    root = raw[0]
    if (root.get("bot_id") or not root.get("user") or root["user"] == owner
            or not re.search(r"(?i):thread:|\bthread\b|串文", root.get("text") or "")
            or len(root["text"]) >= 100 or gate.files(root)):
        return set()
    candidates = [m for m in raw[1:] if m.get("user") and m["user"] != owner
                  and (NUMBER.match((m.get("text") or "").strip()) or OPEN_NUMBER.match((m.get("text") or "").strip()))]
    if (len(candidates) < 2 or not candidates[0].get("bot_id")
            or len({(m.get("bot_id"), m["user"]) for m in candidates}) != 1):
        return set()
    return {m["ts"] for m in candidates}


_PART_START = re.compile(r"^[ \t]*" + _PART + r"(?=$|[ \t.:：-])", re.M)
_PART_END = re.compile(r"(?:(?<!\S)|(?=[（(]))" + _PART + r"[ \t]*$", re.M)
_BUNDLE_HEADER = re.compile(r"^(?:#{1,6}[ \t]*)?(?:(?:X|Twitter)[ \t]+)?thread[:：]?[ \t]*\n", re.I)
_BUNDLE_FOOTER = re.compile(r"(?<=[）)])\[semianalysis\]$", re.I)


def _bundled_numbers(text):
    """Read line-edge counters without splitting the original Slack message or its assets."""
    if "\n" not in text or text.count("/") < 2:
        return None
    # Keep the line boundaries that plain() removes. A linked slide can stand on its own.
    clean = gate.MENTION.sub(" ", gate.LINK.sub(" URL ", text)).replace("*", "").replace("\r", "").strip()
    clean = _BUNDLE_HEADER.sub("", _BUNDLE_FOOTER.sub("", clean)).strip()
    starts = list(_PART_START.finditer(clean))
    prefix = len(starts) >= 2 and starts[0].start() == 0
    marks = starts if prefix else list(_PART_END.finditer(clean))
    if len(marks) < 2:
        return None
    if not prefix and marks[-1].end() != len(clean):
        return []
    numbers = []
    for i, mark in enumerate(marks):
        n, total = map(int, mark.groups())
        if not 1 <= n <= total or (numbers and (n != numbers[-1][0] + 1 or total != numbers[-1][1])):
            return []
        if prefix:
            end = marks[i + 1].start() if i + 1 < len(marks) else len(clean)
            part = clean[mark.end():end].strip()
            # Some authors put the same counter on both ends of each part.
            if tail := END_NUMBER.search(part):
                if tail.groups() != mark.groups():
                    return []
                part = part[:tail.start()].strip()
        else:
            part = clean[marks[i - 1].end() if i else 0:mark.start()].strip()
        # Link slots are resolved (or deferred) against the author's follow-up in supplement().
        if (not part.strip("().* :：-") or PENDING.search(part) or PLACEHOLDER.search(delta._SLOT.sub("", part))
                or TRUNCATED.search(part)):
            return []
        numbers.append((n, total))
    return numbers


def body(raw, owner, focus):
    """Collect the author's copy or an explicit numbered series, never requiring release signals."""
    snippets = []
    numbered = []
    author = raw[0].get("user")
    header = raw[0].get("text") or ""
    cue = focus or HINT.search(header)
    relayed = _relay(raw, owner)
    chatting = False
    pending = False
    for m in raw:
        user = m.get("user")
        if not user or user == owner or (m.get("bot_id") and m["ts"] not in relayed):
            continue
        text = (m.get("text") or "").strip()
        if SCHEDULE.fullmatch(" ".join(text.split())):
            continue
        if addition := APPEND.fullmatch(text):
            if user == author and snippets and not any(
                _no_comma(p["text"]).endswith(_no_comma(addition[1])) for p in snippets
            ):
                snippets.append(m)
            continue
        target, text = delta.quoted(text)
        label = LABEL.match(text) or bool(target)
        line = gate.plain(LABEL.sub("", text))
        if not line:
            continue
        if label and REPLACEMENT.match(text):
            snippets.clear()
            numbered.clear()
            pending = chatting = False
            author = user
        if not label and (CHAT.match(line) or gate.RELEASE.match(line) or gate.FUTURE.match(line)
                          or delta.correction(text) or delta.internal(text)
                          or (m is not raw[0] and gate.files(m) and (
                              delta.artwork_part(text) or (delta._GRAPHIC.search(line) and len(line) < 68)
                          ))):
            continue
        bundled = _bundled_numbers(LABEL.sub("", text))
        if bundled is not None:
            if not bundled:
                return [], None
            numbered.extend((n, total, m) for n, total in bundled)
            continue
        full = NUMBER.match(line) or END_NUMBER.search(line)
        short = OPEN_NUMBER.match(line)
        if full or short:
            n = int((full or short).group(1))
            total = int(full.group(2)) if full else 0
            if n and (not total or n <= total):
                fragment = (NUMBER if NUMBER.match(line) else END_NUMBER if full else OPEN_NUMBER).sub(
                    "", line
                )
                if not fragment.strip("().* :：-") and not gate.LINK.search(text):
                    return [], None
                numbered.append((n, total, m))
                continue
        if PENDING.search(line) or PLACEHOLDER.search(delta._SLOT.sub("", text)):
            if user == author or label:
                pending = True
            continue
        if not label:
            if user != author:
                if not snippets and not chatting and cue and (gate.files(m) or len(line) >= 100):
                    author = user
                else:
                    chatting = True
                    continue
            if (
                META.search(line)
                or (("<@" in text or "<!subteam" in text) and len(line) < 100)
                or (snippets and len(line) < 45 and not gate.files(m))
            ):
                continue
            if chatting and not gate.files(m):
                continue
            if (
                m is raw[0]
                and HINT.search(header)
                and not gate.files(m)
                and len(line) < 100
                and not re.search(r"[。！？.!?]", text)
            ):
                continue
            if len(line) < 24 and not (
                len(line) >= 8 and (cue or gate.files(m) or re.search(r"[。！？!?]$", text))
            ):
                continue
            if m is not raw[0] and len(line) < 36 and not gate.files(m) and not cue:
                continue
            if len(line) < 100 and not (
                cue or gate.files(m) or gate.LINK.search(text) or delta._SLOT.search(text) or re.search(r"[。！？.!?][”’\"']?$", text)
            ):
                continue
        pending = False
        snippets.append(m)
    if numbered:
        totals = {total for _, total, _ in numbered if total}
        if len(totals) > 1:
            return [], None
        expected = next(iter(totals), len(numbered))
        if sorted(n for n, _, _ in numbered) != list(range(1, expected + 1)):
            return [], None
        # The same Slack message may own several consecutive numbers. Include it only once.
        snippets = list({m["ts"]: m for _, _, m in sorted(numbered, key=lambda v: v[0])}.values())
        pending = False
    if pending:
        return [], None
    if snippets:
        if TRUNCATED.search(gate.plain(snippets[-1]["text"])):
            return [], None
        return snippets, None
    for m in raw:
        if m.get("user") and m["user"] != owner and social_editor.official_card(m):
            return [m], m["ts"]
    return [], None


def assemble(raw, owner, prior, *, since, referral=False):
    """Check the root, replies, selected fragments and attachment metadata before making any work."""
    if not raw or raw[0].get("thread_ts") not in (None, "", raw[0]["ts"]):
        return dict(state="missing")
    if gate.incomplete(raw):
        return dict(state="gap")
    t = raw[0]["ts"]
    old = prior.get("social", {})
    messages = {m["ts"]: m for m in raw}
    # Copy extracted from a particular file is no longer verified if that file
    # disappears or changes in place, even when its Slack message is unchanged.
    picks = old.get("mediaPicks")
    if old.get("savedSource") and (expected := (picks or {}).get("textFiles")):
        observed = {
            f["id"]: [m["ts"], f.get("updated"), f.get("size")]
            for m in raw if m["ts"] in picks["messages"] and m.get("user") not in (None, owner)
            for f in gate.files(m) if f["id"] in expected and not delta.missing(f)
        }
        if observed != expected:
            return dict(state="gap", documentChanged=True)
    tags = [
        m
        for m in raw
        if m.get("user") != owner
        and re.search(r"<@" + re.escape(owner) + r"(?:\|[^>]+)?>", m.get("text") or "")
    ]
    direct = bool(tags)
    if (len(raw) == 1 and delta.internal(raw[0].get("text") or "")
            and not LABEL.match(raw[0].get("text") or "") and not delta.quoted(raw[0].get("text") or "")[0]):
        return dict(state="noise")
    if referral and not (direct and any(gate.PUBLISH.search(m.get("text") or "") for m in tags)):
        return dict(state="noise")
    requested = float(tags[-1]["ts"]) if tags else 0
    saved = bool(
        prior.get("body") and prior.get("source") and (not old.get("completeOnly") or old.get("savedSource"))
    )
    bound = old.get("boundToReplies", False)
    if saved:
        parts = old.get("parts") or [t]
        if not set(parts) <= messages.keys():
            return dict(state="gap")
        snippets = [messages[u] for u in parts]
        card = old.get("card")
        matches = (delta.linked_parts(raw, prior["source"], owner)
                   if not card and parts == [t] and not old.get("mediaStamp") else [])
        if matches:
            bound = True
            snippets = matches
            parts = [m["ts"] for m in matches]
        elif old.get("savedSource") and not bound and any(
            old["fragments"].get(m["ts"]) != fragment(m, card) for m in snippets
        ):
            saved = False
    if saved and any(
        float(m["ts"]) >= since
        and m.get("user") != owner
        and REPLACEMENT.match(m.get("text") or "")
        and m["ts"] not in parts
        for m in raw
    ):
        saved = False
    if not saved:
        snippets, card = body(raw, owner, direct)
        if not snippets:
            if (re.fullmatch(r"\s*(?:repost|转发)[:：]?\s*", raw[0].get("text") or "", re.I)
                    and any(m.get("user") == raw[0].get("user") and gate.LINK.search(m.get("text") or "")
                            for m in raw[1:])):
                return dict(state="missing_source", repostLinks=True)
            return dict(state="missing_source")
        parts = [m["ts"] for m in snippets]
    changes = delta.supplement(raw, snippets, owner, curated_since=since if saved else 0,
                               baseline=old.get("curatedThrough")) if not card else {}
    if changes is None:
        return dict(state="gap")
    fragments = {m["ts"]: fragment(m, card) for m in snippets}
    images, media_stamp, missing, videos = delta.attachments(raw, snippets, owner, picks=picks)
    # Deleted Slack media must not erase an existing, complete text translation.
    if (
        missing
        and missing == len(images) and not videos
        and not (saved or (prior.get("body") and fragments == old.get("fragments")))
    ):
        return dict(state="gap")
    tags_text = " ".join(gate.plain(m.get("text") or "") for m in tags)
    wx = bool(re.search(r"wechat|微信|公众号", tags_text, re.I))
    xhs = bool(re.search(r"xhs|rednote|xiaohongshu|小红书", tags_text, re.I))
    platform = (
        "微信和小红书"
        if wx and xhs
        else "微信"
        if wx
        else "小红书"
        if xhs
        else old.get("platform", "中文渠道")
    )
    assigned = direct or bool(saved and old.get("direct"))
    history = old.get("historyOnly", bool(prior.get("blocked") and saved)) and not (
        requested and requested >= since
    )
    material = gate.digest([parts, fragments, card] + ([changes] if changes else []))
    stamp = max(
        float(t), *(max(float(m["ts"]), float((m.get("edited") or {}).get("ts") or 0)) for m in snippets)
    )
    ready = bool(prior or max(requested, stamp) >= since)
    signature = gate.digest([material, assigned, requested, platform, videos, missing, media_stamp])
    result = dict(
        state="go" if ready else "wait",
        completeOnly=True,
        historyOnly=history,
        savedSource=saved,
        signature=signature,
        material=material,
        fragments=fragments,
        parts=parts,
        platform=platform,
        direct=assigned,
        request=requested,
        evidence=stamp,
        missingFiles=missing,
        imageIds=images,
        mediaStamp=media_stamp,
        amendments=changes,
        why=f"正文齐全，Slack 有 {missing} 个附件不可用" if missing else "Slack 讨论已同步，原稿齐全",
    )
    if card:
        result["card"] = card
    if saved:
        result["curatedThrough"] = old.get("curatedThrough") or max(float(m["ts"]) for m in raw)
        if bound:
            result["boundToReplies"] = True
    if picks:
        result["mediaPicks"] = picks
        if len(videos) > 1:
            result["videoIds"] = videos
    if len(videos) == 1:
        result["asset"] = videos[0]
    elif saved and old.get("asset") in videos:
        result["asset"] = old["asset"]
    if saved and old.get("origin"):
        result["origin"] = old["origin"]
    if saved and old.get("via"):
        result["origin"] = [old.get("viaCid", prior["cid"]), old["via"]]
    return result


def fragment(m, card):
    return gate.digest(social_editor.official_card(m) if m["ts"] == card else m.get("text") or "")


def source(inbox, c, raw, item):
    """Use the normalized Slack copy directly. Preserve hyperlinks, line breaks and numbers."""
    lines = []
    by_ts = {m["ts"]: m for m in raw}
    for ts in item["parts"]:
        if ts not in by_ts:
            return ""
        m = by_ts[ts]
        if fragment(m, item.get("card")) != item["fragments"][m["ts"]]:
            return ""
        if not item.get("card") and (addition := APPEND.fullmatch((m.get("text") or "").strip())):
            # Rich blocks contain the same instruction as the unfiltered message.
            m = dict(m, text=addition[1].strip(), blocks=[])
        if m["ts"] == item.get("card"):
            line = social_editor.official_card(m)
        else:
            message = inbox.normalize_message(c, m)
            line = delta.without_visual_note(message["text"], message)
        if not item.get("card"):
            from src.services.proof_guard import urls
            target_id,line = delta.quoted(delta.without_attribution(line))
            for target in urls(m.get("text") or ""):
                if target_id and target.startswith(target_id):
                    continue
                if target not in urls(line) and not (
                        "perplexity.ai/" in target and "Computer" in (m.get("text") or "")):
                    line += " " + target
        lines.append(LABEL.sub("", line).strip())
    if len(lines) != len(item["parts"]) or not all(lines):
        return ""
    return delta.apply("\n\n".join(lines), item.get("amendments", {}))


def scan(desk, allowed, channel, linked, folder, owner, rules, since):
    from src.services import social_feed

    db = desk.inbox.db
    with desk.lock:
        existing = {(r["cid"], r["ts"]): r for r in desk.rows.values()}
    mode = "complete-v2:" + gate.digest([channel, owner, since, sorted(linked)])
    refs = set()

    def inspect(c):
        roots = [t for cid, t in existing if cid == c]
        # Once per existing desk. Keep the incremental index for all other threads.
        db.seed_topics(c, {"source-attachments-v3:" + owner: roots})
        db.seed_bundled_misses(c, since)
        # Repair only previously parked drafts, once. Do not invalidate the channel's index.
        parked = [t for t in roots if existing[c, t].get("parked") == "等待补齐 Slack 原稿"]
        if parked:
            db.seed_topics(c, {"schedule-dates-v1": parked})
        for t, rev in db.social_changes(c, limit=-1, mode=mode, since=since, include=roots):
            try:
                raw = db.thread(c, t) if TS_RE.fullmatch(t) else []
                if not raw or raw[0]["ts"] != t:
                    result = dict(state="missing")
                elif gate.incomplete(raw):
                    result = dict(state="gap")
                else:
                    result = None
                    if any(gate.PERMALINK.search(m.get("text") or "") or gate.files(m) for m in raw):
                        result = social_editor.referral(raw, owner, dict(rules, continuous=True), channel)
                    if result and result["request"] >= since and result.get("screens"):
                        # A request can attach both its own text and an image. Only look up a screenshot
                        # when the message doesn't already supply a usable body or a link.
                        if not result.get("refs") and not body(raw, owner, True)[0]:
                            social_feed.bind_screens(desk.inbox, folder, channel, raw, result, origin=c)
                    if result and result["request"] >= since and result.get("refs"):
                        result["completeOnly"] = True
                        refs.update(
                            root
                            for cid, root in result["refs"]
                            if cid == channel and TS_RE.fullmatch(root) and root != t
                        )
                    else:
                        result = assemble(
                            raw, owner, existing.get((c, t), {}), since=since, referral=c != channel
                        )
                if (c,t) in existing and result.get("state") in ("missing_source", "gap"):
                    result["watchDraft"] = True
                if result.get("state") in ("go", "wait"):
                    from src.services.review_delivery import returned
                    if shots := returned(raw, owner):
                        result["screensByOwner"] = shots
                db.social_checked(c, t, rev, result)
            except Exception as exc:
                log.warning("Slack completeness check deferred (%s)", type(exc).__name__)

    for c in sorted(linked):
        inspect(c)
    inspect(channel)
    # A direct request can reference a pre-cutover message outside the initial set.
    need = [
        root
        for root in refs
        if not (db.social_current(channel, root) or {}).get("completeOnly") and db.message(channel, root)
    ]
    if need:
        db.seed_topics(channel, {"source:" + gate.digest([mode, root]): [root] for root in need})
        inspect(channel)
