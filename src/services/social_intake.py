"""Local, deterministic release checks. No network, translation or Slack mutations."""

from __future__ import annotations

import hashlib
import json
import re

CN = re.compile(
    r"\b(?:xhs|rednote|xiaohongshu|wechat|mandarin|chinese (?:channel|social|version|platform|apps?)s?|china socials?)\b|小红书|微信|公众号|中文",
    re.I,
)
PUBLISH = re.compile(r"\b(?:re)?(?:poa?st(?:ing)?|publish|share|translate)\b|转发|翻译|请发|可以发", re.I)
HOLD = re.compile(
    r"\b(?:hold (?:off|on|until|this)|on hold|under nda|embargo(?:ed)?|wait(?: wait| one sec| until| for |,)|please wait|"
    r"(?:don['’]?t|do not|cannot|can['’]?t|shouldn['’]?t|not to|no need to|stop) (?:re)?(?:poa?st|publish|share|translate)|"
    r"(?:delete|remove|cancel|withdraw|retract|pause) (?:it|this|the (?:post|tweet|thread))|resch(?:edul\w*)?|"
    r"not (?:ready|yet|until|before)|don['’]?t do that yet|needs? (?:approval|review))\b|"
    r"先别发|暂不发|不要发|暂缓|停止发布|取消发布|等通知|请撤回|不用翻译",
    re.I,
)
BAN = re.compile(
    r"\b(?:don['’]?t|do not|never|avoid|not to)\s+(?:re)?(?:poa?st|publish|share)\w*.{0,26}\b(?:china|xhs|chinese|rednote|wechat)\b|"
    r"\bno (?:xhs|wechat|rednote|china post)\b|中国区不发|不发小红书",
    re.I,
)
FUTURE = re.compile(
    r"\b(?:re)?(?:sch|sched\w*|drafted|que(?:ue)?d?|buffered|going (?:out|live)|will (?:be )?poa?st\w*|"
    r"poa?sting (?:now|rn)|later|tomorrow|tmrw?|tmw|next week|after approval|once approved|delay)\b|排期|稍后发|明天发",
    re.I,
)
RELEASE = re.compile(
    r"^(?:(?:ok(?:ay)?|yes(?:sir)?|done|thanks?|just|it['’]?s|i|we|have|has|already|now|also|all|this|that|the|updated|"
    r"new|final|post|thread[s]?|tweet[s]?|it|is|are|been|was|x|one|they|and|successfully|revised)[\s,!.\-]+)*"
    r"(?:re)?(?:poa?sted|published|tweeted|went live|live|out on|out across|went out)\b|"
    r"\b(?:the |this |updated )?(?:post|threads?|it) (?:is|are) (?:now )?(?:out|live) (?:on|across)\b|"
    r"已发布|已经发了|官号已发",
    re.I,
)
CORRECT = re.compile(
    r"\b(?:replac\w*|corrected|correction|typo|remove|revised|edit(?:ed)?|update[ds]?|fix(?:ed)?|"
    r"use this|should (?:read|say)|new (?:version|cut)|instead of|swap|change .{1,40} to)\b|改为|以此为准|更正|删掉|刚改",
    re.I,
)
CHAT = re.compile(
    r"\b(?:congrats|congratulations|welcome|awards?|followers|socials? update|social media update|psa|cc only)\b|辛苦|恭喜",
    re.I,
)
OFFICIAL = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/(?:semianalysis_?|semi_analysis)/status/(\d+)", re.I
)
PERMALINK = re.compile(
    r"https://(?:[\w-]+\.)+slack\.com/archives/([A-Z0-9]+)/p(\d{16})(?:\?thread_ts=(\d+\.\d+))?", re.I
)
RECEIPT = re.compile(
    r"(?:(?:already |have |just |i |we )*(?:poa?sted|published|sent)(?: it)?(?: on| in| to)?\s*(?:xhs|wechat|rednote|xiaohongshu)\b)|"
    r"发过了|已发(?:布)?到|小红书已发|微信已发|https?://(?:www\.)?(?:xiaohongshu\.com/(?:explore|discovery)|xhslink\.com/|rednote\.com/(?:explore/|discovery/|m/))",
    re.I,
)
REPLY = re.compile(
    r"^(?:\S+\s+)?(?:reply|rpely|repl[iy]es|rt\b|can u reply|please reply|repl[y] to)\b", re.I
)
PITCH = re.compile(
    r"(?i)\b(?:gdpx|inferencex|gpu\w*|tpu\w*|chips?|data\s?cent\w*|prices?|power|supply|demand|"
    r"claude|openai|amd|nvidia|china|silicon|intel|hbm|memory|compute|benchmark\w*|costs?|revenue|throughput|tco)\b"
)
LINK = re.compile(r"<?https?://[^\s>]+>?")
MENTION = re.compile(r"<(?:@|!)[^>]+>|:[\w-]+:")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def transient(exc):
    from src.llm.errors import LLMCapacityError, LLMTransportError

    return isinstance(exc, (TimeoutError, ConnectionError, LLMCapacityError, LLMTransportError))


def backoff(attempt, base=60):
    return min(3600, base * 2 ** min(attempt - 1, 7))


def files(m):
    data = list(m.get("files") or [])
    for a in m.get("attachments") or []:
        data.extend(a.get("files") or [])
    return [f for f in data if isinstance(f, dict) and f.get("id")]


def plain(text):
    return " ".join(MENTION.sub(" ", LINK.sub(" ", text)).replace("*", "").split()).strip(" ,:;-.")


def tokens(text):
    return set(re.findall(r"[a-z0-9][a-z0-9.+-]{2,}|[\u4e00-\u9fff]{2,}", plain(text).lower())) - {
        "and",
        "the",
        "for",
        "our",
        "has",
        "are",
        "that",
        "this",
        "have",
        "with",
        "from",
        "will",
        "you",
        "its",
    }


def matches(text, texts):
    words = tokens(text)
    for candidate in texts:
        terms = tokens(candidate)
        shared = len(words & terms)
        if shared >= 3 and shared >= min(10, min(len(words), len(terms)) * 0.45):
            return True
    return False


def match_image(text, candidates):
    """Require a distinctive run of words and a clear lead over the runner-up."""

    def grams(value):
        w = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", value.lower())
        return set(zip(w, w[1:], w[2:]))

    query = grams(text)
    if len(query) < 5:
        return None
    scores = {}
    for root, value in candidates:
        hits = len(query & grams(value))
        if hits >= 5:
            scores[root] = max(hits, scores.get(root, 0))
    best = sorted(scores, key=scores.get, reverse=True)
    if best and (len(best) == 1 or scores[best[0]] > scores[best[1]] * 1.4):
        return best[0]
    return None


def incomplete(raw):
    latest = raw[0].get("latest_reply")
    return (raw[0].get("reply_count") or 0) > len(raw) - 1 or bool(
        latest and not any(m["ts"] == latest for m in raw[1:])
    )


def evaluate(raw, me, policy):
    """An assignment can predate its assets. An image from the owner is a preview, never delivery."""
    if not raw or raw[0].get("thread_ts") not in (None, "", raw[0]["ts"]):
        return {"state": "missing"}
    if incomplete(raw):
        return {"state": "gap"}
    ops = set(policy.get("publishers", ()))
    signals, texts, parts, assets, refs = [], [], [], [], []
    material = {}
    tagged_by = {}
    requested_images = []
    released = asked = named = preview = receipt = hold = 0
    first_release = 0
    embargo = restricted = False
    platform = "中文渠道"
    matched = ""
    root = raw[0]
    headline = plain(root.get("text") or "")
    for m in raw:
        ts = m["ts"]
        at = float(ts)
        user = m.get("user")
        body = m.get("text") or ""
        txt = plain(body)
        fs = files(m)
        if user == me:
            # The continuous reviewer correlates screenshots by their content and platform.
            if policy.get("continuous"):
                continue
            if any(
                (f.get("mimetype") or "").startswith("image/")
                or f.get("filetype") in ("jpg", "png", "jpeg")
                for f in fs + list(m.get("files") or [])
            ):
                preview = at
            if RECEIPT.search(body) or re.match(r"^(?:just |already )?poa?sted\b", txt, re.I):
                receipt = at
            continue
        publisher = user in ops
        tag = bool(me and re.search(r"<@" + re.escape(me) + r"(?:\|[^>]+)?>", body))
        china = CN.search(txt)
        nearby = 0 <= at - tagged_by.get(user, -1000) < 180
        if tag:
            tagged_by[user] = at
        conditional = re.search(
            r"\b(?:do we|how do|why|did you|should we|can we|do you think|in the future|"
            r"if (?:this|it|that|they|you|people) (?:does|work\w*|want\w*|like\w*|is|can|think)|"
            r"after approval|once approved|before launch|after launch)\b",
            txt,
            re.I,
        )
        translation = bool(
            tag
            and re.search(r"\b(?:please |pls |could you |can you )?translate\b|请翻译", txt, re.I)
            and not re.search(r"\b(?:into|to|in) (?!chinese|mandarin|a post)\w+|译成英", txt, re.I)
        )
        # A follow-up after a Chinese preview may just say "please post @owner!".
        # Require an unambiguous order, never a question, schedule or group mention.
        named_order = bool(
            tag
            and body.count("<@") == 1
            and re.fullmatch(
                r"(?:(?:please|pls|plz|kindly|can you|could you)\s+(?:please\s+)?(?:re)?(?:poa?st|publish|share)"
                r"(?:\s+(?:this|it|these|them))?(?:\s+(?:now|asap))?|"
                r"(?:请|麻烦|帮我|请帮我)(?:转发|发布|发)(?:一下|这条|这篇)?)\s*[!！.。]*",
                txt,
                re.I,
            )
        )
        ask = bool(
            (named_order or (china or translation) and PUBLISH.search(txt))
            and (
                tag
                or nearby
                or any(alias.casefold() in txt.casefold() for alias in policy.get("aliases", []) if alias)
                or publisher
                and re.search(r"\b(?:please|pls|plz|let['’]?s|go ahead)\b|请发|可以发", txt, re.I)
            )
            and not CHAT.search(txt)
            and not conditional
            and len(txt) < 450
        )
        directive = bool(
            tag
            and not conditional
            and (
                not txt
                or not CHAT.search(txt)
                and (
                    ask
                    or publisher
                    and (PUBLISH.search(txt) or FUTURE.search(txt) or RELEASE.search(txt) or china)
                    or CORRECT.search(txt)
                )
            )
        )
        if directive:
            named = at
        if (ask or directive) and china:
            wx = re.search(r"wechat|微信|公众号", txt, re.I)
            red = re.search(r"xhs|rednote|xiaohongshu|小红书", txt, re.I)
            platform = "微信和小红书" if wx and red else "微信" if wx else "小红书" if red else "中文渠道"
        timed = bool(
            (tag or publisher)
            and PUBLISH.search(txt)
            and re.search(
                r"\b(?:after|once|when|not before|starting|no earlier than|on or after|at \d|on (?:mon|tue|wed|thu|fri|sat|sun))|等.{0,20}再发",
                txt,
                re.I,
            )
        )
        timed = timed or bool((tag or ask) and PUBLISH.search(txt) and FUTURE.search(txt))
        blocked = bool(
            (timed or HOLD.search(txt) or BAN.search(txt)) and (len(txt) < 450 or m is root or tag)
        )
        if blocked:
            hold = at
            restricted = restricted or bool(BAN.search(txt))
            embargo = (
                embargo
                or (timed and china)
                or bool(re.search(r"\b(?:nda|embargo|hold until|not before)\b", txt, re.I))
            )
        if (
            not policy.get("continuous") and (
                publisher
                and RECEIPT.search(body)
                or any(
                    re.search(r"\b" + re.escape(alias) + r" (?:already )?posted\b", txt, re.I)
                    for alias in policy.get("aliases", [])
                    if alias
                )
            )
            and "?" not in txt
            and not FUTURE.search(txt)
        ):
            receipt = at
        if ask and not blocked and not FUTURE.search(txt) and at >= policy.get("member_since", 0):
            asked = at
            if re.search(r"(?i)these|repost|转发|这几|这张", txt):
                requested_images = [f["id"] for f in fs if (f.get("mimetype") or "").startswith("image/")]
            if publisher and re.search(
                r"\b(?:now|asap|go ahead|approved|cleared)\b|现在|可以发", txt, re.I
            ):
                restricted = embargo = False
        direct_links = OFFICIAL.findall(body) if publisher else []
        cards = []
        for card in m.get("attachments") or []:
            target = card.get("from_url") or card.get("title_link") or card.get("original_url") or ""
            if direct_links and (not target or set(OFFICIAL.findall(target)) & set(direct_links)):
                cards.append((card.get("text") or card.get("title") or "")[:1500])
        verified = any(matches(card, texts) for card in cards)
        announced = (
            publisher
            and RELEASE.search(txt)
            and not re.search(
                r"\?|not posted|not live|(?:earlier|previous|another|last) post|(?:minutes?|hours?) ago|will be|should be|to be posted",
                txt,
                re.I,
            )
        )
        if (
            publisher
            and not blocked
            and not FUTURE.search(txt)
            and (verified or (announced and not (cards and not verified)))
        ):
            released = at
            first_release = first_release or at
            if verified:
                matched = direct_links[0]
        if fs:
            assets.extend(
                (
                    f["id"],
                    str(f.get("updated") or f.get("timestamp") or ""),
                    f.get("name", ""),
                    f.get("mimetype", ""),
                )
                for f in fs
            )
        if directive or ask:
            for cid, code, parent in PERMALINK.findall(body):
                refs.append([cid, parent or code[:-6] + "." + code[-6:]])
        author = user == root.get("user")
        content = (
            len(txt) >= 65
            or (len(txt) >= 24 and fs)
            or (m is root and len(txt) >= 28)
            or (author and re.match(r"^\(?\d+/\d*", txt))
        )
        if at > max(released, asked) > 0 and not (author or publisher or directive or CORRECT.search(txt)):
            content = False
        status_only = publisher and (announced or FUTURE.match(txt))
        if content and not status_only:
            texts.append(txt)
            parts.append(ts)
        if (
            m is root
            or (content and not status_only and not (directive or ask or blocked))
            or (CORRECT.search(txt) and not (announced and len(txt) < 60))
        ):
            material[ts] = digest(body)
        if (
            content
            or blocked
            or fs
            or m is root
            or directive
            or ask
            or verified
            or announced
            or CORRECT.search(txt)
            or (publisher and FUTURE.search(txt))
        ):
            signals.append([ts, body, [(a["id"], a.get("updated")) for a in fs], cards])
    sig = digest([signals, assets, preview, receipt])
    mark = max(asked, named)
    evidence = max(asked, released)
    details = dict(
        signature=sig,
        material=digest([material, assets]),
        fragments=material,
        direct=bool(mark),
        platform=platform,
        parts=parts,
        official=matched,
        evidence=evidence,
        request=mark,
        preview=preview,
        receipt=receipt,
        refs=refs,
        files=[a[0] for a in assets],
        screens=requested_images,
    )
    if first_release:
        details["firstRelease"] = first_release
    if asked:
        details["order"] = asked
    if max(receipt, preview) and max(receipt, preview) >= mark:
        state = "sent" if receipt else "preview"
    elif restricted or embargo or hold and hold >= evidence:
        state = "hold"
    elif not evidence:
        state = "wait" if mark or texts or assets else "noise"
    elif not mark and (
        evidence < policy.get("proactive_since", 0)
        or REPLY.search(headline)
        or CHAT.search(headline)
        or len(" ".join(texts)) < 75
        or not PITCH.search(" ".join(texts))
    ):
        state = "context"
    elif requested_images or refs and (not texts or asked):
        state = "link"
    elif not texts and not (assets and asked):
        state = "missing_source"
    else:
        state = "go"
    reason = (
        "已明确要求中文渠道发稿" if asked else "已核对同题官号原帖" if matched else "运营已确认对外发布"
    )
    if (
        not mark
        and root.get("user") in policy.get("series_authors", ())
        and re.search(r"(?i)inferencex|accelerators?|tpu\w*|tok/s", headline + " " + " ".join(texts))
    ):
        reason, details["platform"] = "已公开，符合作者指定系列", "小红书"
    return dict(details, state=state, why=reason if state in ("go", "link") else "")
