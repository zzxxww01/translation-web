"""Bounded links between a Slack reminder, its exact question and a later acknowledgement."""
from __future__ import annotations

import re
from urllib.parse import urlencode, urlsplit

from src.services.leaf_inbox import digest

_POINTER = re.compile(
    r"<?(https://[\w.-]+\.slack\.com/archives/([CG][A-Z0-9]+)/p(\d{16})(?:\?[^<>\s|]*)?)(?:\|[^<>]+)?>?"
)
_ACCESS = re.compile(r"(?i)\b(?:credentials?|passwords?|login|sign[ -]in|passcode|access code)\b|密码|凭据|验证码")
_ACK = re.compile(r"(?i)\b(?:i(?:['’]ll| will)|i am|working on|on it|got it|i can|will do)\b|我会|收到|在处理")
_REMINDER = re.compile(r"(?i)\b(?:respond|reply|follow up|check (?:it|this)|see (?:it|this)|look at this)\b|回复|跟进|看一下")


def _workspace(url):
    try:
        p = urlsplit(url)
        if p.scheme == "https" and p.hostname and p.hostname.endswith(".slack.com") and not p.username:
            return p.hostname.removesuffix(".slack.com").removesuffix(".enterprise")
    except ValueError:
        pass
    return ""


def _jump(cid, ts, root):
    target = dict(tc=cid, t=root, at=ts) if root != ts else dict(c=cid, at=ts)
    return "/slack?" + urlencode(target)


def _linked(db, auth, allowed, msg, cid):
    """Do not look up links outside this account's visible channels or fetch URLs."""
    text = (msg.get("text") or "").strip()
    links = _POINTER.findall(text)
    if not links and _REMINDER.search(text) and not msg.get("thread_ts"):
        prior = db.previous_message(cid, msg["ts"], seconds=60)
        if (not prior or prior.get("user") != msg.get("user") or prior.get("thread_ts")
                or prior.get("bot_id")):
            return
        match = _POINTER.fullmatch((prior.get("text") or "").strip())
        if match:
            links = [match.groups()]
    if len(links) != 1:
        return
    url, channel, code = links[0]
    workspace = _workspace(auth.get("url", ""))
    if not workspace or workspace != _workspace(url) or channel not in allowed:
        return
    ts = code[:10] + "." + code[10:]
    if float(ts) > float(msg["ts"]):
        return
    return channel, ts


def _answer(question, cid, events, auth):
    ts, user = question["ts"], question.get("user")
    root = question.get("thread_ts") or ts
    me = auth["user_id"]
    explicit = f"<@{me}>" in (question.get("text") or "")
    account = bool(_ACCESS.search(question.get("text") or ""))
    for event in events.get(cid, []):
        delta = float(event["ts"]) - float(ts)
        if delta <= 0:
            continue
        if delta > 48 * 3600:
            break
        same = event["root"] == root
        if event["candidate"] and (same or event["user"] == user):
            break
        if not event["own"]:
            continue
        text = event["text"].strip()
        tagged = re.match(r"^<@([A-Z0-9]+)(?:\|[^>]+)?>", event.get("raw", ""))
        flat = root == ts and event["root"] == event["ts"] and explicit
        access_reply = account and _ACCESS.search(text) and re.search(r"(?i)here (?:is|are)|shared|已发|如下", text)
        if not text or not (same or flat and (tagged and tagged[1] == user or access_reply)):
            continue
        if account and access_reply:
            # This fact is sufficient for a follow-up. Never put an account secret into a new draft.
            text = "已在频道回应账号交接请求。"
        elif _ACCESS.search(text) or not (same or _ACK.search(text)):
            continue
        return dict(mine=True, text=text[:480], at=float(event["ts"]), url=_jump(cid, event["ts"], event["root"]))


def enrich(desk, allowed, auth, events, entries):
    """Do not merge task state. A channel acknowledgement says nothing about publication."""
    for key, (row, item) in entries.items():
        if item["kind"] not in ("dm", "channel") or item["state"] != "open":
            continue
        db = desk.inbox.db
        cid, ts = row["cid"], row["ts"]
        question = db.message(cid, ts)
        if not question:
            continue
        context = []
        if item["kind"] == "dm":
            target = _linked(db, auth, allowed, question, cid)
            if not target:
                continue
            cid, ts = target
            question = db.message(cid, ts)
            if (not question or question.get("bot_id") or not question.get("user") or
                    question.get("user") == auth["user_id"]):
                continue
            root = question.get("thread_ts") or ts
            if root != ts and not db.message(cid, root):
                continue
            linked = digest([cid, ts, "followup"])
            if linked in entries and entries[linked][1]["kind"] == "channel":
                item["linkedId"] = linked
            who = (getattr(desk.inbox, "_users", {}).get(question["user"]) or {}).get("name") or allowed[cid]
            context.append(dict(mine=False, text=(question.get("text") or "")[:1200], at=float(ts),
                                author=who, url=_jump(cid, ts, root)))
        ack = _answer(question, cid, events, auth)
        if ack:
            context.append(ack)
            item["acknowledgedAt"] = ack["at"]
        if context:
            item["context"] = context
            item["version"] = digest([item["version"], context, item.get("linkedId")])


def readable(text, desk, allowed):
    """Render cached names for the reader without changing draft identity or fetching profiles."""
    def channel(match):
        name = allowed.get(match[1])
        return "#" + name.lstrip("#") if name else match[0]

    def person(match):
        user = match[1]
        if user == desk.inbox.auth().get("user_id"):
            return "@你"
        name = (getattr(desk.inbox, "_users", {}).get(user) or {}).get("name") or match[2]
        return "@" + name if name else match[0]

    text = re.sub(r"<#([CG][A-Z0-9]+)(?:\|[^>]+)?>", channel, text)
    text = re.sub(r"<@([UW][A-Z0-9]+)(?:\|([^>]+))?>", person, text)
    return text.replace(":technologist:", "🧑‍💻")


def display(view, desk, allowed):
    if view["kind"] not in ("channel", "dm"):
        return view
    note = readable(view.get("note") or "", desk, allowed)
    if (view.get("title") in ("回复 Slack 讨论", "回复私信") and _ACCESS.search(note)
            and re.search(r"(?i)\bsocials?\b|社媒", note)):
        view["title"] = "跟进社媒账号交接"
    view["note"] = note
    if view.get("context"):
        view["context"] = [dict(x, text=readable(x["text"], desk, allowed)) for x in view["context"]]
    return view
