"""Follow-ups belong to one Slack account. No model calls, Slack writes or translation jobs."""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from src.core.file_utils import write_json_atomic
from src.services.leaf_inbox import digest
from src.services.review_actions import Conflict

_REQUEST = re.compile(r"\b(?:can|could|would|will) (?:you|u)\b|\b(?:please|pls|plz|lmk|let me know)\b|请|麻烦|能否|帮我|可以|需要你|能不能", re.I)
_TRANSLATE = re.compile(r"\btranslat\w*|翻译|译成|中文版|中文化", re.I)
_LONG = re.compile(r"\b(?:articles?|newsletter|long[- ]form|substack|reports?|blog posts?|essays?)\b|文章|长文|研报", re.I)
_MEDIA = re.compile(r"\b(?:subtitle\w*|captions?|transcript\w*|transcrib\w*|dubb?\w*|voice[- ]?over|edit|cut)\b|字幕|转写|配音|剪辑|剪成", re.I)
_CLIP = re.compile(r"\b(?:videos?|audio|podcasts?|clips?|footage|recordings?|transcript\w*|subtitles?|dubbing)\b|视频|音频|播客|字幕|配音|录音", re.I)
_HOLD = re.compile(r"不用|取消|撤回|别做|无需|不要|不需要|\b(?:cancelled|never mind|nevermind|no need|don't|don’t|do not|hold off|ignore this)\b", re.I)
_TAG = re.compile(r"<@([A-Z0-9]+)(?:\|[^>]*)?>")
_KINDS = {"dm", "channel", "article", "media", "other", "asset"}


def signature(msg):
    return digest([msg.get("user"), msg["ts"], msg.get("text"), msg.get("thread_ts")])


def _classify(msg, cid, auth):
    if msg.get("bot_id") or not msg.get("user") or msg["user"] == auth["user_id"]:
        return None
    text = msg.get("text") or ""
    tags = _TAG.findall(text)
    named = bool(auth.get("user") and re.search(r"\b" + re.escape(auth["user"]) + r"\b", text[:80], re.I))
    if auth["user_id"] not in tags and (tags or not (cid.startswith("D") or named)):
        return None
    text = _TAG.sub("", text).strip()
    if not text or _HOLD.search(text):
        return None
    request = _REQUEST.search(text)
    verb = re.match(r"(?:translate|subtitle|transcribe|dub|翻译|加字幕|剪辑)\b", text, re.I)
    if request or verb:
        if _CLIP.search(text) and (_MEDIA.search(text) or _TRANSLATE.search(text)):
            return "media", "查看音视频处理要求"
        if _LONG.search(text) and _TRANSLATE.search(text):
            return "article", "查看长文翻译要求"
        if _TRANSLATE.search(text) or re.search(r"\b(?:repost|post this|publish)\b|转发|发帖", text, re.I):
            return None  # Handled by the existing translation queue.
    if request or re.search(r"[?？]", re.sub(r"<?https?://\S+", "", text)):
        return ("dm", "回复私信") if cid.startswith("D") else ("channel", "回复 Slack 讨论")
    return None


def _detect(desk, cid, ts, auth, since):
    messages = desk.inbox.db.thread(cid, ts)
    for msg in reversed(messages):
        if float(msg["ts"]) <= since:
            break
        if msg.get("user") == auth["user_id"]:
            break
        if hit := _classify(msg, cid, auth):
            text = _TAG.sub("", msg.get("text", ""))
            note = " ".join(re.sub(r"<https?://[^>]+>|https?://\S+", "〔链接〕", text).split())
            return dict(cid=cid, ts=msg["ts"], stamp=signature(msg), kind=hit[0], title=hit[1],
                        note=note[:280], direct=auth["user_id"] in _TAG.findall(msg.get("text", "")),
                        root=ts, author=msg.get("username") or "")
    return None


def _new(desk, allowed, since):
    # Read only the revision index on idle polls. A changed root invalidates just that conversation.
    auth = desk.inbox.auth()
    versions = desk.inbox.db.recent_social_versions(allowed, since)
    cache = desk.followup_cache
    for key in set(cache) - versions.keys():
        del cache[key]
    for (cid, root), rev in versions.items():
        key = cid, root
        if digest([cid, root]) in desk.rows:
            continue
        stamp = auth["user_id"], since, rev
        if key not in cache or cache[key][0] != stamp:
            cache[key] = stamp, _detect(desk, cid, root, auth, since)
        if cache[key][1]:
            yield cache[key][1]


def _read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _entries(desk, allowed):
    with desk.lock:
        folder = desk.path / "followups"
        config = _read(folder / "sources.json")
        if not config:
            return {}
        changes = _read(folder / "states.json")
        result = {}
        for row in [*_new(desk, allowed, config["since"]), *config["entries"]]:
            c, t = row["cid"], row["ts"]
            if c not in allowed or row["kind"] not in _KINDS:
                continue
            msg = desk.inbox.db.message(c, t)
            if not msg or signature(msg) != row["stamp"]:
                continue
            # Never trust a stored navigation URL or a client-supplied channel.
            root = msg.get("thread_ts") or t
            if root != t and not desk.inbox.db.message(c, root):
                continue
            target = dict(c=c) if c.startswith("D") and root == t else dict(tc=c, t=root)
            key = digest([c, t, "followup"])
            mark = changes.get(key, {})
            status = "done" if mark.get("done") and mark.get("stamp") == row["stamp"] else row.get("state", "open")
            result[key] = row, {
                "id": key, "kind": row["kind"], "state": status, "version": digest([row, mark]),
                "title": row["title"], "note": row["note"], "draft": row.get("draft", ""),
                "author": row.get("author") or allowed[c], "conversation": allowed[c],
                "postedAt": float(t), "direct": row.get("direct", False),
                "url": "/slack?" + urlencode(target), "reviewId": row.get("reviewId", ""),
            }
        return result


def items(desk, allowed):
    return sorted((v for _, v in _entries(desk, allowed).values()), key=lambda item: -item["postedAt"])


def mark(desk, allowed, key, version, done):
    with desk.lock:
        source, item = _entries(desk, allowed)[key]
        if item["kind"] == "asset":
            raise KeyError(key)
        if item["version"] != version:
            raise Conflict("跟进状态已变化，请刷新后再试")
        folder = desk.path / "followups"
        states = _read(folder / "states.json")
        changes = dict(stamp=source["stamp"], done=done, count=states.get(key, {}).get("count", 0) + 1)
        states[key] = changes
        write_json_atomic(folder / "states.json", states, indent=None)
        return dict(item, state="done" if done else source.get("state", "open"), version=digest([source, changes]))
