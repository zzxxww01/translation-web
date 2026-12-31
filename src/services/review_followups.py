"""Follow-ups belong to one Slack account. No model calls, Slack writes or translation jobs."""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from src.core.file_utils import write_json_atomic
from src.services.leaf_inbox import digest
from src.services.review_actions import Conflict
from src.services.slack_inbox import message_permalink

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


_QUESTION = re.compile(r"^(?:hey[,! ]*|hi[,! ]*)?(?:(?:do|did|are|were|have|could|can|will|would|should) (?:you|we)\b"
                       r"|(?:what|which|when|where|how|who) (?:is|are|was|did|do|can|should|would)\b|你(?:能|有|是|会|知道)|是否|能否)", re.I)
_SOCIAL = re.compile(r"\b(?:this |the |a )?(?:tweet|repost|social post|post about|post for|post below)\b|(?:这条|这篇)?(?:推文|帖子|社媒文案)", re.I)


def _classify(msg, cid, auth, links):
    if msg.get("bot_id") or not msg.get("user") or msg["user"] == auth["user_id"]:
        return None
    text = msg.get("text") or ""
    tags = _TAG.findall(text)
    named = bool(auth.get("user") and re.search(r"\b" + re.escape(auth["user"]) + r"\b", text[:80], re.I))
    if auth["user_id"] not in tags and (tags or not (cid.startswith("D") or named)):
        return None
    text = _TAG.sub("", text).strip()
    from src.services.social_changes import audit
    if audit(msg.get("text") or ""):
        return ("dm" if cid.startswith("D") else "channel", "核查社媒发布情况并回复")
    if not text or _HOLD.search(text):
        return None
    request = _REQUEST.search(text)
    verb = re.match(r"(?:(?:translate|subtitle|transcribe|dub)\b|翻译|加字幕|剪辑)", text, re.I)
    if request or verb:
        if _TRANSLATE.search(text) and (_SOCIAL.search(text) or (len(text) > 420 and not links)):
            return None
        if (_CLIP.search(text) or "media" in links) and (_MEDIA.search(text) or _TRANSLATE.search(text)):
            if re.search(r"subtitle|字幕", text, re.I):
                return "media", "制作视频字幕"
            if re.search(r"transcri|转写", text, re.I):
                return "media", "转写音视频"
            return "media", "处理音视频"
        if (_LONG.search(text) or "articles" in links) and _TRANSLATE.search(text):
            return "article", "翻译长文"
        if _TRANSLATE.search(text) or re.search(r"\b(?:repost|post this|publish)\b|转发|发帖", text, re.I):
            return None  # Handled by the existing translation queue.
    if request or _QUESTION.search(text) or re.search(r"[?？]", re.sub(r"<?https?://\S+", "", text)):
        return ("dm", "回复私信") if cid.startswith("D") else ("channel", "回复 Slack 讨论")
    return None


_CANCEL = re.compile(
    r"^(?:(?:ok|actually|sorry|update)[,，! .]*)?(?:never ?mind|disregard (?:this|that)|ignore (?:this|that)"
    r"|cancel(?:led)?|no longer needed|no need (?:anymore|to (?:reply|translate|check))|不用了|不需要了|取消了?|撤回)[.!。！,，\s]*$", re.I,
)
_PENDING = re.compile(
    r"[?？]|^(?:thanks?(?: you)?|ok(?:ay)?|sure|got it|noted|on it|checking|one sec|will do|收到|好的?|谢谢|稍等)[!.。！\s]*$"
    r"|\b(?:will|(?:i|we)['’]ll|let me|going to|need to|can you|could you)\b|再看|我看看|我查|稍后|等下|等会|回头|确认一下", re.I,
)
_MATERIAL = {"article": "articles", "media": "media"}
_ASK = {"article": "Could you send the link to the article you’d like translated?",
        "media": "Could you share the source file or a link to the clip?"}


def separate_request(messages, cid, auth):
    """A link/file assignment must not also translate the Slack instruction as a short post."""
    from src.services.review_materials import source_links

    for msg in reversed(messages):
        if not _TRANSLATE.search(msg.get("text") or ""):
            continue
        links = source_links(msg)
        if not links and messages and msg is not messages[0]:
            links = source_links(messages[0])
        hit = _classify(msg, cid, auth, links)
        return bool(hit and hit[0] in _MATERIAL)
    return False


def _inspect(desk, cid, root, auth, since):
    from src.services.review_materials import source_links

    from src.services.social_intake import incomplete

    events = []
    messages = desk.inbox.db.thread(cid, root)
    if not messages or messages[0]["ts"] != root or incomplete(messages):
        return []
    parent_links = {}
    for msg in messages:
        t, user = msg["ts"], msg.get("user")
        if not user or msg.get("bot_id"):
            continue
        mine = user == auth["user_id"]
        recent = float(t) > since
        links = source_links(msg) if not mine else {}
        if t == root:
            parent_links = links
        if not recent and not links:
            continue
        raw = msg.get("text") or ""
        text = _TAG.sub("", raw).strip()
        hit = _classify(msg, cid, auth, links or parent_links) if recent else None
        candidate = None
        if hit:
            note = " ".join(re.sub(r"<https?://[^>]+>|https?://\S+", "〔链接〕", text).split())
            candidate = dict(cid=cid, ts=t, stamp=signature(msg), kind=hit[0], title=hit[1],
                             note=note[:280], direct=auth["user_id"] in _TAG.findall(raw),
                             root=root, author=msg.get("username") or
                             getattr(desk.inbox, "_users", {}).get(user, {}).get("name") or
                             ("" if cid.startswith("D") else user))
        # Retain only the local hints needed to reconcile a task. No private file URLs.
        answer = mine and re.search(r"[\w\u4e00-\u9fff]", re.sub(r":[\w+-]+:", "", text)) and not _PENDING.search(text)
        cancelled = bool(_CANCEL.fullmatch(text) or re.match(
            r"^(?:please\s+)?(?:hold off|pause this|stop translating|先别翻|暂停制作|先等一下)", text, re.I))
        if not (cid.startswith("D") or candidate or links or answer or cancelled or mine):
            continue
        events.append(dict(root=root, ts=t, user=user, candidate=candidate, links=links,
                           answer=bool(answer), cancel=cancelled, own=mine,
                           raw=raw[:120] if mine and not cid.startswith("D") else "",
                           text=text[:500] if links or mine else ""))
    return events


def _new(desk, auth, versions, since):
    # Unchanged roots only participate via their cached signals, including old roots with a new reply.
    cache = desk.followup_cache
    for key in set(cache) - versions.keys():
        del cache[key]
    events = {}
    for (cid, root), rev in versions.items():
        key = cid, root
        stamp = auth["user_id"], auth.get("user"), since, rev
        if key not in cache or cache[key][0] != stamp:
            cache[key] = stamp, _inspect(desk, cid, root, auth, since)
        events.setdefault(cid, []).extend(cache[key][1])
    for batch in events.values():
        batch.sort(key=lambda e: float(e["ts"]))
    return events


def _matches_subject(title, text):
    names = set(re.findall(r"[a-z][a-z0-9-]{4,}", title.lower())) - {
        "audio", "video", "article", "clips", "podcast", "slack", "channel", "subtitle", "chinese",
    }
    return bool(names.intersection(re.findall(r"[a-z][a-z0-9-]+", text.lower())))


def _evidence(row, user, root, events):
    """Threads match by root. A flat DM only answers the nearest request in the same exchange."""
    c, t, kind = row["cid"], row["ts"], row["kind"]
    flat = c.startswith("D") and t == root
    field = _MATERIAL.get(kind)
    material = {}
    reason = ""
    receipt = ""
    interrupted = False
    for event in events:
        delta = float(event["ts"]) - float(t)
        same = event["root"] == root
        author = user == event["user"]
        adjacent = flat and event["ts"] == event["root"] and -300 <= delta <= 48 * 3600
        if delta > 0 and event["candidate"] and (same or adjacent):
            # Don't attribute an answer to an earlier question.
            if not field or event["candidate"]["kind"] == kind:
                break
        if field and event["links"].get(field):
            related = delta >= 0 and _matches_subject(row["title"], event["text"])
            if same or (author and ((adjacent and delta <= 900) or related)):
                if material.get("thread_ts") != event["root"]:
                    material = dict(channel_id=c, thread_ts=event["root"], **{field: []})
                for link in event["links"][field]:
                    if link not in material[field]:
                        material[field].append(link)
        if delta <= 0:
            continue
        if event["cancel"] and author and (same or adjacent):
            reason, receipt = "withdrawn", event["ts"]
            break
        if kind not in ("channel", "dm"):
            continue
        if adjacent and not event["own"]:
            interrupted = True
        exact = flat and event["own"] and row.get("draft") and row["draft"].strip() == event["text"]
        # A long gap, topic change or a mere acknowledgement is not evidence of an answer.
        close_reply = adjacent and not interrupted and (delta <= 1800 or re.match(
            r"^(?:yes|no|confirmed|correct|done|sure)\b|^(?:是的|不是|没问题|确认了)", event["text"], re.I))
        if exact or (event["answer"] and (same or close_reply)):
            reason, receipt = "reply", event["ts"]
            break
    return reason, receipt, material


def _view(row, msg, root, events, changes, name):
    c, t, kind = row["cid"], row["ts"], row["kind"]
    target = dict(c=c) if c.startswith("D") and root == t else dict(tc=c, t=root)
    key = digest([c, t, "followup"])
    mark = changes.get(key, {})
    reason, receipt, material = _evidence(row, msg.get("user"), root, events)
    status = row.get("state", "open")
    draft, note = row.get("draft", ""), row["note"]
    if kind in _MATERIAL:
        if material:
            if status == "waiting":
                note = "素材已到，" + ("可以开始做字幕。" if "字幕" in row["title"] else "请查看原始要求。")
            status, draft = "open", ""
        else:
            status, draft = "waiting", draft or _ASK[kind]
    if mark.get("stamp") == row["stamp"]:
        if mark.get("done"):
            reason = "manual"
        elif mark.get("receipt") == receipt:
            reason = ""
    return {
        "id": key, "kind": kind, "state": "done" if reason else status,
        "version": digest([row, mark, receipt, material]), "resolvedBy": reason, "receipt": receipt,
        "title": row["title"], "note": note, "draft": draft, "material": material or None,
        "author": row.get("author") or name, "conversation": name, "postedAt": float(t), "messageTs": t,
        "direct": row.get("direct", False), "url": "/slack?" + urlencode(target), "reviewId": row.get("reviewId", ""),
    }


def _read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _selected_media(desk, allowed):
    if not getattr(desk, "complete_only", False):
        return
    for entry in desk.rows.values():
        info = entry.get("social") or {}
        c = entry.get("cid")
        if (not info.get("asset") or c not in allowed or info.get("viaCid", c) not in allowed
                or entry.get("blocked") or info.get("historyOnly") or entry.get("state") not in ("ready", "done")):
            continue
        yield entry


def _add_media(desk, videos, changes, result, allowed, base):
    """Only use the exact editorial cut, never an alternate upload or historical draft."""
    from src.services.review_materials import source_links
    from src.services.social_feed import latest

    covered = {link.get("file_id") for _, item in result.values()
               for link in (item.get("material") or {}).get("media", [])}
    for entry in videos:
        c, root = entry["cid"], entry["ts"]
        fid = entry["social"]["asset"]
        if fid in covered or not latest(desk.inbox.db, entry):
            continue
        for msg in desk.inbox.db.thread(c, root):
            link = next((x for x in source_links(msg).get("media", []) if x.get("file_id") == fid), None)
            if not link:
                continue
            covered.add(fid)
            key = digest([c, root, fid, "subtitles"])
            stamp = digest([fid, link.get("version")])
            mark = changes.get(key, {})
            done = mark.get("stamp") == stamp and mark.get("done")
            row = dict(cid=c, ts=msg["ts"], stamp=stamp, kind="media")
            task = "视频字幕" if link["kind"] == "video" else "音频双语稿"
            result[key] = row, dict(id=key, version=digest([stamp, mark]), kind="media",
                state="done" if done else "open", resolvedBy="manual" if done else "", receipt="",
                title=task + " · " + entry["title"], note="与配文共用指定素材", author=entry["who"],
                conversation=allowed[c], postedAt=float(msg["ts"]), direct=False, draft="",
                reviewId=entry["id"], messageTs=msg["ts"], permalink=message_permalink(base, c, msg["ts"], root),
                material=dict(channel_id=c, thread_ts=root, media=[link]), url=entry["slack_url"])
            break


def _entries(desk, allowed):
    with desk.lock:
        folder = desk.path / "followups"
        config = _read(folder / "sources.json")
        if not config:
            return {}
        changes = _read(folder / "states.json")
        result = {}
        auth = desk.inbox.auth()
        versions = desk.inbox.db.recent_social_versions(allowed, config["since"])
        # The curated anchors can predate the incremental index. Validate them independently.
        anchors = {}
        for row in config["entries"]:
            c, t = row["cid"], row["ts"]
            if c not in allowed:
                continue
            msg = desk.inbox.db.message(c, t)
            if msg and (not msg.get("thread_ts") or desk.inbox.db.message(c, msg["thread_ts"])):
                anchors[c, t] = signature(msg)
        videos = list(_selected_media(desk, allowed))
        cuts = [(v["id"], v["version"], v["social"]["asset"]) for v in videos]
        base = auth.get("url", "")
        stamp = auth["user_id"], auth.get("user"), base, dict(allowed), versions, config, changes, anchors, cuts
        if desk.followup_snapshot and desk.followup_snapshot[0] == stamp:
            return desk.followup_snapshot[1]
        events = _new(desk, auth, versions, config["since"])
        detected = (e["candidate"] for batch in events.values() for e in batch if e["candidate"])
        for row in [*detected, *config["entries"]]:
            c, t = row["cid"], row["ts"]
            if c not in allowed or row["kind"] not in _KINDS:
                continue
            msg = desk.inbox.db.message(c, t)
            if not msg or signature(msg) != row["stamp"]:
                continue
            root = msg.get("thread_ts") or t
            if root != t and not desk.inbox.db.message(c, root):
                continue
            view = _view(row, msg, root, events.get(c, []), changes, allowed[c])
            view["permalink"] = message_permalink(base, c, t, root)
            result[view["id"]] = row, view
        from src.services.review_context import enrich
        enrich(desk, allowed, auth, events, result)
        _add_media(desk, videos, changes, result, allowed, base)
        desk.followup_snapshot = stamp, result
        return result


def source(desk, allowed, key, version):
    """Resolve the actual question and its image evidence only on a deliberate open."""
    from src.services.review_materials import materials
    from src.services.review_context import readable

    row, item = _entries(desk, allowed)[key]
    if item["kind"] not in ("dm", "channel") or item["state"] != "open":
        raise KeyError(key)
    c, t = row["cid"], row["ts"]
    db = desk.inbox.db
    msg = db.message(c, t)
    if version != item["version"] or not msg or signature(msg) != row["stamp"]:
        raise Conflict("原消息已更新，请重新打开")
    root = msg.get("thread_ts") or t
    inputs = [msg]
    if root != t:
        parent = db.message(c, root)
        if parent:
            inputs.insert(0, parent)
    elif c.startswith("D"):
        prior = db.previous_message(c, t, seconds=30)
        if (prior and prior.get("user") == msg.get("user") and not prior.get("thread_ts")
                and not (prior.get("text") or "").strip() and prior.get("files")):
            inputs.insert(0, prior)
    messages = [desk.inbox.normalize_message(c, m) for m in inputs]
    selected = {"ts": root, "social": {"parts": [m["ts"] for m in inputs]}}
    pack = materials(selected, messages)
    return {"text": readable(messages[-1].get("text", "")[:1200], desk, allowed),
            "images": [f["id"] for f in pack["files"]][:6]}


def items(desk, allowed):
    return sorted((v for _, v in _entries(desk, allowed).values()),
                  key=lambda item: (not item["direct"], -item["postedAt"]))


def mark(desk, allowed, key, version, done):
    with desk.lock:
        source, item = _entries(desk, allowed)[key]
        if item["kind"] == "asset":
            raise KeyError(key)
        if item["version"] != version:
            raise Conflict("跟进状态已变化，请刷新后再试")
        folder = desk.path / "followups"
        states = _read(folder / "states.json")
        changes = dict(stamp=source["stamp"], done=done, receipt=item["receipt"], count=states.get(key, {}).get("count", 0) + 1)
        states[key] = changes
        write_json_atomic(folder / "states.json", states, indent=None)
        return _entries(desk, allowed)[key][1]
