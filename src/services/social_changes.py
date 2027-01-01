"""Deterministic updates to a specific Slack source. No external links are fetched."""

from __future__ import annotations

import re

from src.services import social_intake as gate
from src.services.proof_guard import urls

# A request to audit publishing is a task even if it mentions posting and translation.
_AUDIT = re.compile(
    r"\b(?:make sure|check|verify|confirm|ensure|report|double.check)\b.{0,130}"
    r"\b(?:posted|published|shared|posts?|reposts?|social platforms?|cross.posted)\b|"
    r"\b(?:have|did|were|are)\s+(?:we|you|u|all the posts)\b.{0,50}\b(?:post|share|publish|sent)\w*\b|"
    r"(?:核查|检查|确认|看看|核对).{0,48}(?:是否.{0,12}发|漏发|发过|发完|发了|都发)",
    re.I | re.S,
)
_ASK = re.compile(r"\b(?:can|could|would|will) (?:you|u|we)\b|\b(?:please|plz|pls|lmk)\b|请|麻烦|帮我", re.I)
_OPERATION = re.compile(
    r"\b(?:post|publish|share|translate|repost|upload|schedule|send|check|update|confirm|make sure|let me know)\b"
    r"|发帖|发布|确认|帮我|转发|翻译",
    re.I,
)
_WAIT = re.compile(
    r"\b(?:will (?:post|send|share|add|drop)|waiting (?:on|for)) (?:the |a )?(?:link|url)\b"
    r"|\b(?:link|url) (?:to (?:come|follow)|coming|pending|tbd)\b|稍后.{0,6}链接",
    re.I,
)
_LINK = re.compile(
    r"^(?:(?:updated|new|correct(?:ed)?|final|replace(?:ment)?|use|here.s|here is|the)\s*)*"
    r"(?:the )?(?:(?:article|chart|source|post|curve|full|new|updated|correct(?:ed)?|final) )?"
    r"(?:link|url)(?: (?:here|instead|is|updated))?$|^(?:新|更新|更正|替换|原文|最终)?链接$",
    re.I,
)
_SLOT = re.compile(
    r"\[(?:(?:insert|add) )?(?:(?:article|newsletter) )?(?:link|url|链接)(?: to (?:the )?(?:article|newsletter))?\](?!\()",
    re.I,
)
_HANDLE = re.compile(
    r"(?<![\w@])([\w.-]+)(?:['’]s)?\s+(?:official\s+)?(?:(?:X|Twitter)\s+)?"
    r"(?:handle|tag|account)\s*(?:is|:|should be)\s*(@[a-zA-Z0-9_]{1,30})\b",
    re.I,
)
_TAG_EDIT = re.compile(r"(@[\w]+)\s*(?:to|→|->|should be|改为)\s*(@[\w]+)", re.I)
_EDIT = re.compile(
    r"^(?:correction|fix|typo|更正|修正)\s*[:：]\s*[“\"]?([^”\"\n]{1,90}?)[”\"]?\s*"
    r"(?:\bshould (?:read|be)\b|->|→|改为|应为)\s*[“\"]?([^”\"\n]{1,90}?)[”\"]?[。.]?$",
    re.I,
)
_GRAPHIC = re.compile(
    r"(?:\b(?:replace(?:ment)?|new|updated?|corrected|fixed|revised|final)\b\s*(?:the |this |these |second |first )?"
    r"(?:images?|charts?|graphics?|plots?|figures?|pic(?:ture)?s?|version|png|photo|visuals?)\b"
    r"|\buse (?:this|these)\b|^(?:updated|fixed|corrected|revised|final)[.! ]*$|替换|更正|改用|新版|用这|更新图)",
    re.I,
)
_INDEX = re.compile(r"(?:image|chart|graphic|fig(?:ure)?|pic(?:ture)?|图)\s*#?\s*(\d+)|第\s*(\d+)\s*张", re.I)
_EXCLUDE = re.compile(
    r"\b(?:screenshot|screen shot|posted on|live on|for reference|example only|for posterity)\b|截图|仅供参考", re.I
)
_VIDEO_REPLACEMENT = re.compile(
    r"^(?:(?:please |pls )?use (?:this|the new|this new) (?:vid(?:eo)?|clip|cut|version|one)\b"
    r"|(?:updated?|corrected|final|new|replacement|fixed) (?:vid(?:eo)?|clip|cut)\b"
    r"|(?:请)?(?:改用|替换成|用这)(?:这|个|一|版|段)*(?:视频|片子|版))", re.I,
)
_POST_GRAPHIC = re.compile(
    r"(?:(?:additional |more |extra )?(?:images?|pictures?|charts?|graphics?|figures?|pics?|配图|补图|图)"
    r"(?: for (?:the |this )?(?:post|thread|tweet|article|carousel))?|这张图配正文|这(?:张|些)是配图)[.! :：]*", re.I,
)
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_PART_ART = re.compile(
    r"(?:source: [\w& .-]{1,40},\s*)?(?:updated |corrected |replacement |new )?"
    r"(?:pictures?|pics?|images?|charts?|graphics?|figures?) for (?:the )?"
    r"(?:(?:tweet|post|message|thread|part) #?([1-9]\d?)|"
    r"([1-9]\d?(?:st|nd|rd|th)?|" + "|".join(_ORDINALS) + r") (?:tweet|post|message|thread|part))"
    r"|(?:更新|更正)?(?:第\s*([1-9]\d?)\s*[条段]的?配图|图配第\s*([1-9]\d?)\s*[条段])", re.I,
)


def artwork_part(text):
    """Only a whole instruction assigns an image to a particular part."""
    match = _PART_ART.fullmatch(text.strip(" .*:：。!"))
    if not match:
        return None
    token = next(x for x in match.groups() if x).lower()
    return _ORDINALS.index(token) + 1 if token in _ORDINALS else int(re.match(r"\d+", token)[0])


def _place(images, positions, number, new, replace):
    insert = len(images)
    if replace:
        for i in reversed(range(len(images))):
            if positions.get(images[i]["id"]) == number:
                insert = i
                del images[i]
    images[insert:insert] = new
    positions.update({f["id"]: number for f in new})
    # A cover or any other unnumbered graphic keeps its place.
    slots = [i for i, f in enumerate(images) if f["id"] in positions]
    ordered = sorted((images[i] for i in slots), key=lambda f: positions[f["id"]])
    for i, file in zip(slots, ordered):
        images[i] = file


def audit(text):
    return bool(
        _AUDIT.search(text)
        and ("<@" in text or "<#" in text or _ASK.search(text) or "?" in text or "？" in text)
    )


def internal(text):
    return audit(text) or bool(
        _ASK.search(text)
        and _OPERATION.search(text)
        and ("<@" in text or "<#" in text or "?" in text or "？" in text)
    )


def link_line(text):
    return bool(urls(text) and _LINK.fullmatch(gate.plain(text).strip(" :：-!")))


def correction(text):
    return (
        _HANDLE.search(text)
        or _TAG_EDIT.search(text)
        or _EDIT.fullmatch(text)
        or link_line(text)
        or _WAIT.search(text)
        or audit(text)
    )


def supplement(raw, snippets, owner, *, curated_since=0, baseline=None):
    """Collect only editorial changes from source authors, never operator reactions/receipts."""
    authors = {m.get("user") for m in [raw[0], *snippets]} - {owner, None}
    after = snippets[0]["ts"]
    chosen = {m["ts"] for m in snippets}
    waiting, link, renames = False, "", {}
    edits = []
    slots = sum(len(_SLOT.findall(m.get("text") or "")) for m in snippets)
    existing = any(urls(m.get("text") or "") for m in snippets)
    for m in raw:
        if m["ts"] <= after or m.get("user") not in authors or m.get("bot_id") or m["ts"] in chosen:
            continue
        text = (m.get("text") or "").strip()
        if (
            _EXCLUDE.search(text)
            or max(float(m["ts"]), float((m.get("edited") or {}).get("ts") or 0)) < curated_since
        ):
            continue
        change = _HANDLE.search(text) or _TAG_EDIT.search(text)
        if change:
            renames["@" + change[1].lstrip("@")] = change[2]
            continue
        if (fix := _EDIT.fullmatch(text)) and not urls(text):
            edits.append([fix[1], fix[2]])
            continue
        if _WAIT.search(text):
            waiting = True
        refs = urls(text)
        later = not curated_since or (baseline and float(m["ts"]) > baseline)
        if len(refs) == 1 and (
            link_line(text)
            or (
                (waiting or slots or (not existing and later))
                and not gate.plain(text)
                and not re.search(
                    r"(?i)(?:^https?://(?:[^/]+\.)?(?:slack\.com|x\.com|twitter\.com|linkedin\.com)/)",
                    refs[0],
                )
            )
        ):
            link, waiting = refs[0], False
    if waiting or slots > 1 or (slots and not link):
        return None
    return dict(link=link, handles=renames, edits=edits) if link or renames or edits else {}


def apply(source, patch):
    for before, after in patch.get("edits", []):
        pattern = r"(?<![\w.])" + re.escape(before) + r"(?![\w]|\.\d)"
        if len(re.findall(pattern, source)) == 1 and not any(before in u for u in urls(source)):
            source = re.sub(pattern, lambda _: after, source)
    for old, new in patch.get("handles", {}).items():
        source = re.sub(r"(?<![\w@])" + re.escape(old) + r"(?!\w)", lambda _: new, source, flags=re.I)
    if link := patch.get("link"):
        targets = urls(source)
        if _SLOT.search(source):
            source = _SLOT.sub(lambda _: link, source, count=1)
        elif link not in targets:
            if len(targets) == 1:
                source = source.replace(targets[0], link, 1)
            else:
                source = source.rstrip() + "\n\n" + link
    return source


def redistributed(snippets):
    """An author can move charts 2..N out of part 1 and attach each to its matching part."""
    first = snippets[0]
    group = gate.files(first)
    count = len(group)
    if count < 2 or len(snippets) < count or not all(missing(f) for f in group[1:]):
        return set()
    total = None
    for index, part in enumerate(snippets[:count], 1):
        number = re.search(r"(?:^|\s)(\d+)/(\d+)(?=\s|$)", part.get("text") or "")
        if (
            not number
            or int(number[1]) != index
            or int(number[2]) < count
            or total
            and number[2] != total
            or part.get("user") != first.get("user")
        ):
            return set()
        total = number[2]
        present = [f for f in gate.files(part) if not missing(f)]
        if (
            len(present) != 1
            or not (present[0].get("mimetype") or "").startswith("image/")
            or not re.match(rf"^0*{index}[-_. ]", present[0].get("name") or "")
        ):
            return set()
    return {f["id"] for f in group[1:]}


def attachments(raw, snippets, owner, *, picks=None):
    """Select source files and explicit replacements. Keep visual identity separate from translation."""
    parts = {m["ts"] for m in snippets}
    authors = {m.get("user") for m in [raw[0], *snippets]} - {owner, None}
    # Carry over the reviewed messages, never a detached list of file URLs.
    # Re-read their current files. An edit, removal or newer correction still wins.
    chosen = set((picks or {}).get("messages", ()))
    archives = set((picks or {}).get("archives", ()))
    order = (picks or {}).get("order", ())
    through = float((picks or {}).get("through", 0))
    images, videos, documents = [], [], {}
    positions = {}
    superseded = redistributed(snippets) | set((picks or {}).get("exclude", ()))
    replacement = None
    for m in raw:
        previous, replacement = replacement, None
        text = (m.get("text") or "").strip()
        selected = m["ts"] in chosen
        if through and float(m["ts"]) <= through and not selected:
            continue
        # A curated source can be a Slack app relay. Do not extend that trust
        # to the app's other replies (or the reviewer's own screenshots).
        if not m.get("user") or m["user"] == owner:
            continue
        if not selected and (m["user"] not in authors or (m.get("bot_id") and m["ts"] not in parts)):
            continue
        packs = gate.files(m)
        if not packs:
            if not selected and _VIDEO_REPLACEMENT.match(text) and not _EXCLUDE.search(text):
                replacement = m
            continue
        primary = selected or m["ts"] in parts or m is raw[0]
        if not selected and m is not raw[0] and _EXCLUDE.search(text) and (not primary or len(text) < 80):
            continue
        new, clips = [], []
        for f in packs:
            if f["id"] in superseded:
                continue
            mime = f.get("mimetype") or ""
            if mime.startswith("video/"):
                if not missing(f):
                    clips.append(f)
            elif selected and (mime == "application/msword" or mime.endswith(".wordprocessingml.document")):
                documents[f["id"]] = f
            elif selected and f["id"] in archives and (f.get("filetype") == "zip" or mime == "application/zip"):
                documents[f["id"]] = f
            elif not mime or mime.startswith("image/") or missing(f):
                new.append(f)
        if clips:
            follows = (previous and not text and previous["user"] == m["user"]
                       and 0 <= float(m["ts"]) - float(previous["ts"]) <= 600)
            if not selected and (_VIDEO_REPLACEMENT.match(text) or follows):
                videos.clear()
            videos.extend(clips)
        if not new:
            continue
        if m is not raw[0] and m["ts"] not in parts and (number := artwork_part(text)):
            _place(images, positions, number, new, _GRAPHIC.search(text))
        elif not primary and _GRAPHIC.search(text):
            match = _INDEX.search(text)
            if match:
                slot = int(match[1] or match[2]) - 1
                if 0 <= slot < len(images):
                    if slot_number := positions.get(images[slot]["id"]):
                        positions.update({f["id"]: slot_number for f in new})
                    images[slot : slot + 1] = new
                else:
                    images.extend(new)
            elif len(new) == 1 and len(images) > 1 and any(map(missing, images)):
                images[next(i for i, f in enumerate(images) if missing(f))] = new[0]
            else:
                images = new
        elif primary or not text or _POST_GRAPHIC.fullmatch(text):
            images.extend(new)
        # A later upload may replace the first graphic. Order only files still
        # present in the selected messages, before processing newer corrections.
        if selected and order and len(images) == len(order):
            available = {f["id"]: f for f in images}
            if len(available) == len(order) and available.keys() == set(order):
                images[:] = [available[fid] for fid in order]
    photos = {f["id"]: f for f in images}
    cuts = {f["id"]: f for f in videos}
    stamp = gate.digest([
        (k, f.get("updated"), f.get("size"), f.get("mimetype"), missing(f))
        for k, f in (photos | cuts | documents).items()
    ])
    return list(photos), stamp, sum(map(missing, photos.values())), list(cuts)


def missing(f):
    return f.get("file_access") in ("check_file_info", "file_not_found", "deleted") or f.get("mode") == "tombstone"


def linked_parts(raw, source, owner):
    """Bind a legacy header to replies with distinct, substantial verbatim passages from its saved copy."""

    def phrases(text):
        tokens = re.findall(r"[\w%$]+", text.casefold())
        return {tuple(tokens[i : i + 5]) for i in range(len(tokens) - 4)}

    wanted = phrases(source)
    if len(wanted) < 4 or len(phrases(raw[0].get("text") or "") & wanted) >= 3:
        return []
    matched, covered = [], set()
    author = raw[0].get("user")
    for m in raw[1:]:
        if not m.get("user") or m["user"] == owner:
            continue
        if m["user"] != author and not raw[0].get("bot_id"):
            continue
        text = m.get("text") or ""
        if _EXCLUDE.search(text) or internal(text):
            continue
        windows = phrases(text)
        common = windows & wanted
        if len(common - covered) >= 4 and len(common) >= 0.40 * min(len(windows), len(wanted)):
            matched.append(m)
            covered.update(common)
    return matched if len(covered) >= 0.45 * len(wanted) else []


def without_visual_note(text, message):
    """Only strip a final '+ viz' assignment backed by a real Slack mention and visual."""
    parts = message.get("segments") or []
    if not parts or parts[-1].get("type") != "mention":
        return text
    handle = parts[-1].get("text") or ""
    if not handle.startswith("@") or not any(
        (f.get("mimetype") or "").startswith(("video/", "image/")) for f in message.get("files") or []
    ):
        return text
    _, _, last = (message.get("text") or "").rstrip().rpartition("\n")
    if not re.fullmatch(r"[ \t]*\+[ \t]*viz[ \t]+" + re.escape(handle), last, re.I):
        return text
    head, _, tail = text.rstrip().rpartition("\n")
    return head.rstrip() if head.strip() and tail == last else text


def without_attribution(text):
    return re.sub(
        r"(?im)(?:^|\n)[ \t]*(?:sent by\s+)?@?[\w .()（）-]{1,80}['’]s\s+Computer\s*"
        r"\(https://(?:www\.)?perplexity\.ai/[^\s)]+\)\s*$",
        "",
        text,
    ).rstrip()


_TARGET = r"<?(https://(?:www\.)?(?:x|twitter)\.com/[a-zA-Z0-9_]{1,15}/status/\d+)(?:[/?#|][^\s<>]*)?>?"
_QUOTED = re.compile(
    r"^\s*(?:(?:(?:<@[\w]+>|@[\w.-]+|please|pls|can (?:you|u)|could you)[ ,\t]+)*"
    r"(?:reply to|qt|qrt|quote tweet)(?: this)?\s+(?:x\.com/[^\s]+\s+\()?"
    + _TARGET
    + r"\)?\s+with\s*[:：]?\s+|(?:x\.com/[^\s]+\s+\()?"
    + _TARGET
    + r"\)?\s+(?:qt rt|qrt|qt|reply)\s*[:：]\s*)(.+)$",
    re.I | re.S,
)


def quoted(text):
    """Keep an explicit quote/reply destination separate from the text to translate."""
    if match := _QUOTED.match(text):
        return (match[1] or match[2]), match[3].strip()
    return "", text
