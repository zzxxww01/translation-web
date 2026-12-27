"""Per-owner Slack evidence. Read changed threads once; never upload the owner's screenshots."""

from __future__ import annotations

import logging
import re
import unicodedata


from src.core.file_utils import write_json_atomic
from src.services import social_intake as gate, social_reports

log = logging.getLogger(__name__)
DAY = 86400
SITES = {
    "小红书": re.compile(r"小红书|(?:xhs|rednote|xiaohongshu)(?:link)?\b", re.I),
    "微信": re.compile(r"微信|公众号|\bwechat\b|mp\.weixin\.qq\.com", re.I),
}
POST_URL = re.compile(
    r"https?://(?:(?:www\.)?(?:xiaohongshu\.com/(?:explore|discovery)/|xhslink\.com/|rednote\.com/(?:explore/|discovery/|m/))|mp\.weixin\.qq\.com/s)",
    re.I,
)
PLATFORM = r"(?:xhs|rednote|xiaohongshu|wechat|微信|公众号|小红书)"
LIVE = re.compile(
    rf"\b(?:poa?sted|published|shared|went live|is live)\s+(?:(?:it|this)\s+)?(?:to|in|on)\s+{PLATFORM}\b"
    rf"|{PLATFORM}\s+(?:(?:has been|is|was|went)\s+)?(?:live|published|posted)\b"
    rf"|{PLATFORM}\s*(?:已(?:经)?发(?:布|过)?|发过了|发好了|发布成功)|已(?:经)?发(?:布|过)?(?:在|到|至|了)?\s*{PLATFORM}",
    re.I,
)
DOUBT = re.compile(
    r"[?？]|\b(?:not|never|if|should|could|would|when|who|to be|isn.t|haven.t|hasn.t|didn.t|unpublished|deleted|removed)\b|没发|尚未|还没|未发|撤回|草稿|下架|待发布|定时发布|已删除",
    re.I,
)
CHANGES = re.compile(
    r"\b(?:correction|corrected|change[ds]?|replace[ds]?|withdrawn|retract\w*|updates?|updated|newer|stale|outdated|supersede\w*|wrong|inaccurate|invalid|expir\w*|slow down|stop|hold|pause|wait)\b|"
    r"更正|有误|过时|过期|失效|更新|修订|暂缓|暂停|撤稿|先别发|不要发|不再发|暂停发布|发错",
    re.I,
)
PRIVATE = re.compile(r"xox[abp]-|password|验证码|(?:key|token)=|<mailto:|[\w.+-]+@[\w.-]+\.\w+", re.I)
UI = re.compile(
    r"笔记预览|封面预览|创作服务平台|图片编辑|视频文件|草稿|设置封面|定时发布|保存草稿|公众号编辑|预览效果|笔记编辑|发布设置|合成预览|预览文章|保存为草稿"
)
SUCCESS = re.compile(r"发布成功|群发成功|已发布|已群发|发布于\s*\d|发布记录|published successfully", re.I)
STOP = set(
    "https about that they data their this with from been using these right great than most have more after full next just which there over highest performance news breaking team thank results latest published posted post socials please today also available platform launch benchmark model semianalysis".split()
)


def clean(text, limit=450):
    if PRIVATE.search(text):
        return ""
    return gate.plain(text)[:limit]


def sites(text):
    return [site for site, pattern in SITES.items() if pattern.search(text)]


def receipt(text):
    # Link parameters and question marks in quoted note titles aren't questions about delivery.
    line = re.sub(r"【[^】]*】|\[[^\]]*\]", " ", gate.LINK.sub(" ", text))
    return bool(
        (POST_URL.search(text) or LIVE.search(line))
        and not (DOUBT.search(line) or gate.FUTURE.search(line) or gate.HOLD.search(line))
    )


def fold(text):
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch)
    )


def subject(text):
    terms = {w.strip(".+-") for w in gate.tokens(fold(text))}
    return {t for t in terms - STOP if len(t) > 3 and re.search("[a-z\u4e00-\u9fff]", t)}


def refs(text):
    return [cid + ":" + (t or n[:-6] + "." + n[-6:]) for cid, n, t in gate.PERMALINK.findall(text)]


def key(c, t):
    return c + ":" + t


def build(inbox, folder, channel, rows, me, ops, public, old, now, since, image_since, screen_text):
    """Store only useful public excerpts and local OCR. DM discussion is never forwarded."""
    out = []
    saved = {}
    retry = 0
    head = []
    if public:
        for m in rows:
            if m.get("user") and m["user"] != me:
                line = clean(m.get("text") or "", 300)
                if len(line) >= 16:
                    head.append(line)
                if len(head) >= 3:
                    break
    synopsis = " ".join(head)[:650]
    for m in rows:
        who = m.get("user")
        if not who or m.get("bot_id") or float(m["ts"]) < since:
            continue
        text = m.get("text") or ""
        at = max(float(m["ts"]), float((m.get("edited") or {}).get("ts") or 0))
        msg = dict(at=at, ts=m["ts"], refs=refs(text), official=gate.OFFICIAL.findall(text))
        line = clean(text)
        if who == me or who in ops:
            if receipt(text):
                confirmed = sites(" ".join(POST_URL.findall(text) + LIVE.findall(gate.LINK.sub(" ", text))))
                out.append(dict(msg, kind="receipt", sites=confirmed, text=(line + " " + synopsis).strip()))
            if (
                who == me
                and at >= image_since
                and (public or channel.startswith("C") or sites(text) or msg["refs"])
            ):
                for f in m.get("files") or []:
                    fid = f.get("id", "")
                    if not (
                        re.fullmatch(r"F[A-Z0-9]{6,20}", fid)
                        and f.get("user", me) == me
                        and (
                            f.get("mimetype", "").startswith("image/")
                            or f.get("filetype") in ("png", "jpg", "jpeg")
                        )
                    ):
                        continue
                    mark = gate.digest([fid, f.get("updated"), f.get("size")])
                    note = old.get("images", {}).get(mark, {})
                    if not note or note.get("retry", float("inf")) <= now:
                        try:
                            ocr = screen_text(inbox, folder, channel, rows, fid)
                            if not ocr:
                                raise ValueError("No recognized text")
                            note = dict(text=gate.plain(ocr)[:3600])
                        except Exception as exc:
                            attempts = note.get("attempts", 0) + 1
                            note = dict(attempts=attempts, retry=now + gate.backoff(attempts))
                            log.info("Screenshot check deferred (%s)", type(exc).__name__)
                    saved[mark] = note
                    if "retry" in note:
                        retry = min(retry or note["retry"], note["retry"])
                        continue
                    ocr = note["text"]
                    compact = re.sub(r"\s+", "", ocr)
                    kind = "preview" if UI.search(compact) else "screen"
                    if (
                        kind != "preview"
                        and SUCCESS.search(compact)
                        and sites(compact)
                        and not DOUBT.search(compact)
                    ):
                        kind = "published"
                    out.append(dict(msg, kind=kind, sites=sites(compact), text=ocr))
        if public and line and who != me:
            if CHANGES.search(line) or gate.HOLD.search(line) or gate.BAN.search(line):
                out.append(dict(msg, kind="update", text=line, sites=[]))
            elif public and len(line) >= 60 and (gate.PITCH.search(line) or re.search(r"\d", line)):
                out.append(dict(msg, kind="story", text=line, sites=[]))
    return dict(events=out, images=saved, retry=retry)


def refresh(inbox, folder, channel, public, scope, me, rules, policy, now, screen_text, cache):
    path = folder / "signals" / (gate.digest([me, channel]) + ".json")
    public = set(public)
    ops = set(rules.get("publishers", []))
    last_review = max((r.get("through", 0) for r in policy.get("reviewed", {}).values()), default=0)
    # The earlier backlog was already checked by hand. Keep a month of overlapping previews.
    image_since = max(policy["since"], last_review - 31 * DAY)
    identity = gate.digest(["v3", me, sorted(ops), sorted(public), policy["since"], image_since])
    since = max(policy["since"], int(now // DAY) * DAY - 90 * DAY)
    versions = inbox.db.recent_social_versions(scope, since)
    cached = cache.get(channel)
    if cached and cached[0] == identity and cached[1] == versions and now < cached[2]:
        return cached[3]
    previous = social_reports.read(path)
    prior = previous.get("threads", {}) if previous.get("identity") == identity else {}
    current = {}
    for (c, t), version in versions.items():
        k = key(c, t)
        before = prior.get(k, {})
        if before.get("version") == version and not (0 < before.get("retry", 0) <= now):
            current[k] = before
            continue
        rows = inbox.db.thread(c, t)
        entry = build(
            inbox, folder, c, rows, me, ops, c in public, before, now, since, image_since, screen_text
        )
        current[k] = dict(entry, version=version)
    if prior != current or previous.get("identity") != identity:
        path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        write_json_atomic(path, dict(identity=identity, threads=current), indent=None)
    refresh_at = min((v["retry"] for v in current.values() if v["retry"]), default=float("inf"))
    monitor = Monitor(inbox.db, current)
    cache[channel] = (identity, versions, refresh_at, monitor)
    return monitor


def numbers(txt):
    return set(re.findall(r"\d+(?:\.\d+)?", txt.replace(",", "")))


def measures(text):
    return set(re.findall(r"(\d+(?:\.\d+)?)\s*(?:x\b|倍|%|×)", fold(text)))


def normalized(text):
    text = re.sub(r"#[^\s#]+", "", gate.plain(text))
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", fold(text))


def same_text(a, b):
    """Compare substantive copy, tolerating a few OCR errors and excluding hashtags."""
    if min(len(a), len(b)) < 28:
        return False
    if a in b or b in a:
        return True
    left, right = ({v[i : i + 5] for i in range(len(v) - 4)} for v in (a, b))
    return len(left & right) >= max(16, 0.32 * min(len(left), len(right)))


class Monitor:
    def __init__(self, db, threads):
        self.db = db
        self.events = [
            (root, e, subject(e["text"]), normalized(e["text"]))
            for root, r in threads.items()
            for e in r["events"]
        ]
        self.matches = {}

    def check(self, c, t, item, prior, after, order):
        cache_key = gate.digest(
            [c, t, item, prior.get("title"), prior.get("body"), prior.get("source"), after, order]
        )
        if cache_key not in self.matches:
            self.matches[cache_key] = self.compare(c, t, item, prior, after, order)
        return self.matches[cache_key]

    def compare(self, c, t, item, prior, after, order):
        root = key(c, t)
        via = key(item.get("viaCid", c), item.get("via", ""))
        src = ""
        if self.db is not None and item.get("parts"):
            from src.services.social_editor import official_card

            src = " ".join(
                official_card(m) if m["ts"] == item.get("card") else (m.get("text") or "")
                for m in self.db.thread(c, t)
                if m["ts"] in item.get("parts", ())
            )
        src = src or prior.get("source", "") or ""
        title = normalized(prior.get("title", ""))
        body = normalized(prior.get("body", ""))
        content = normalized(src)
        terms = subject(src)
        target = set(sites(item["platform"]))
        delivered = set()
        values = numbers(src)
        results = measures(src)
        facts = []
        for origin, e, words, norm in self.events:
            kind = e["kind"]
            if e["at"] <= after:
                continue
            same = origin == root
            related = root in e["refs"] or item.get("official") and item["official"] in e["official"]
            if same and e["ts"] in item.get("parts", ()) and kind in ("story", "update"):
                continue
            if kind == "story" and (same or e["at"] <= float(t)):
                continue
            line = e["text"]
            shared = terms & words
            if kind in ("screen", "preview", "published", "receipt"):
                if target and e["sites"] and not target.intersection(e["sites"]):
                    continue
                if order and e["at"] <= order and target and not e["sites"]:
                    continue
                exact = (
                    same_text(content, norm) or same_text(body, norm) or (len(title) >= 10 and title in norm)
                )
                observed = measures(line)
                if results and observed and results.isdisjoint(observed):
                    continue
                if kind == "receipt":
                    # A new referral can reuse a much older thread that already has other receipts.
                    reply = origin == via and e["at"] > max(float(t), order, item.get("request", 0))
                    if not (same or related or reply):
                        if not exact:
                            # A different cut of the same result is coverage, not proof this copy was posted.
                            if (
                                results
                                and results == observed
                                and len(shared) >= 4
                                and len(shared) / max(1, min(len(terms), len(words))) >= 0.30
                            ):
                                if len(target) == 2:
                                    delivered.update(e["sites"])
                                    continue
                                return [], dict(
                                    action="covered", reason="其他讨论串已有同平台同组结果的发布链接或回执"
                                )
                            continue
                        if values - numbers(line) and numbers(line) - values:
                            continue
                elif not exact:
                    # A name or a couple of numbers can be shared by unrelated posts.
                    if not (same and len(shared) >= 3 and len(values & numbers(line)) >= 3):
                        continue
                if len(target) == 2 and kind in ("receipt", "published", "preview"):
                    delivered.update(e["sites"])
                    continue
                if kind in ("receipt", "published"):
                    where = "、".join(e["sites"]) or "中文渠道"
                    return [], dict(
                        action="posted", reason=f"{where} {social_reports.day(e['at'])} 已有同稿发布回执"
                    )
                if kind == "preview":
                    return [], dict(
                        action="covered", reason="已匹配你的中文编辑预览，收起重复稿，暂无发布回执"
                    )
                continue
            if kind == "story" and line.lower() in gate.plain(src).lower():
                continue
            if e["at"] <= max(order, float(t)) and kind == "update" and not related:
                continue
            enough = len(shared) >= 3 and (
                len(shared) >= 0.30 * min(len(terms), len(words)) or len(shared) >= 7
            )
            if not (
                same
                or related
                or (origin == via and kind == "update")
                or enough
                or (shared and same_text(content, norm))
            ):
                continue
            facts.append((e["at"], "原串" if same else "相关讨论", line))
        facts = sorted(set(facts), reverse=True)[:12]
        if delivered:
            remaining = target - delivered
            if remaining:
                return facts, dict(action="partial", remaining=remaining.pop())
            return [], dict(action="covered", reason="微信和小红书均已有同稿预览或发布记录")
        return facts, None
