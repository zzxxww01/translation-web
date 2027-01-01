"""Local, permission-scoped inputs for the workbench. Never fetch a URL during discovery."""
from __future__ import annotations

import re

from src.services.slack_inbox import FILE_ID_RE, _is_slack_file_url, article_links, media_links, parse_slack_text
from src.services.social_intake import files

_QUOTE = re.compile(
    r"(?:\b(?:qt|qrt|quote(?:[- ]?tweet)?|quote post)\b|引用|转推)[^<>\n]{0,42}?"
    r"(?<!\S)<?(https://(?:www\.)?(?:x|twitter)\.com/[a-zA-Z0-9_]{1,15}/status/\d+)(?=[\s>/|?#]|$)", re.I,
)
_IMAGES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


def materials(row, messages):
    """Only selected source parts, never a later discussion screenshot or alternate cut."""
    social = row.get("social") or {}
    parts = set(social.get("parts") or [row["ts"]])
    selected = {social.get("asset"), *social.get("videoIds", ())}
    ids = social.get("imageIds")
    chosen = {}
    quote = ""
    for msg in messages:
        if msg.get("is_me"):
            continue
        text = msg.get("text") or ""
        if msg["ts"] == row["ts"] or msg["ts"] in parts:
            # Normalized Slack links may have a human label hiding the status URL.
            segments = msg.get("segments") or []
            line = "".join(s.get("url") or s.get("text", "") for s in segments) or text
            if not quote and (match := _QUOTE.search(line)):
                quote = match.group(1)
            if not quote:
                from src.services.social_changes import quoted
                quote = quoted(line)[0] or quoted(text)[0]
        for file in msg.get("files") or []:
            fid = file.get("id") or ""
            mime = file.get("mimetype") or ""
            if not FILE_ID_RE.fullmatch(fid) or fid in chosen:
                continue
            if mime in _IMAGES and (fid in ids if ids is not None else msg["ts"] in parts):
                kind = "image"
            elif fid in selected and mime.startswith(("video/", "audio/")):
                kind = mime.split("/")[0]
            else:
                continue
            chosen[fid] = dict(id=fid, name=file.get("name") or fid, kind=kind, size=file.get("size") or 0)
    output = list(chosen.values())
    if ids is not None:
        output = [chosen[fid] for fid in ids if fid in chosen] + [f for f in output if f["kind"] != "image"]
    return {"files": output, "quote": quote}


def source_links(msg):
    """Use Slack's existing import allowlists. These helpers don't query the Slack user directory."""
    text = msg.get("text") or ""
    raw = []
    for f in files(msg):
        if not FILE_ID_RE.fullmatch(f["id"]) or f.get("file_access") in ("deleted", "tombstone", "check_file_info"):
            continue
        try:
            if _is_slack_file_url(f.get("url_private") or ""):
                raw.append(f)
        except ValueError:
            continue
    if not (raw or "https://" in text or msg.get("attachments")):
        return {}
    segments = parse_slack_text(text, lambda u: u)
    segments += [dict(type="link", url=link.rstrip(".,)，。")) for link in re.findall(r"(?<!<)https://[^\s<>|]+", text)]
    data = [dict(segments=segments, files=raw, attachments=msg.get("attachments"))]
    links = {"articles": article_links(data), "media": media_links(data, limit=10)}
    for entry in links["media"]:
        if fid := entry.get("file_id"):
            f = next(f for f in raw if f["id"] == fid)
            entry["version"] = str(f.get("updated") or f.get("timestamp") or f.get("created") or fid)
    return {k: v for k, v in links.items() if v}


def image_bundle(inbox, pack):
    """Bound the archive, never trust a Slack filename, and fail instead of returning a partial zip."""
    from io import BytesIO
    from zipfile import ZipFile

    from src.services.slack_inbox import SlackInboxError

    images = [f for f in pack["files"] if f["kind"] == "image"]
    if not images or len(images) > 30:
        raise ValueError("请逐张下载配图")
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for number, entry in enumerate(images, 1):
            try:
                path, mime, _ = inbox.file(entry["id"])
                if mime not in _IMAGES or data.tell() + path.stat().st_size > 40 * 1024 * 1024:
                    raise ValueError("配图格式或大小超出打包限制，请逐张下载")
                suffix = mime.split("/")[1]
                archive.writestr(f"{number:02}.{suffix}", path.read_bytes())
            except (SlackInboxError, OSError) as exc:
                raise ValueError("部分配图未能读取，请重试或逐张下载") from exc
    return data.getvalue()
