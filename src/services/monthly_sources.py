"""Calendar-month metrics from scoped exports. No guessing from screenshots or engagement text."""

from __future__ import annotations

import csv
import datetime as dt
import io
import re

from src.services import social_monthly as mo, social_reports

FILE = re.compile(
    r"(?i)^(?=[^/\\\x00-\x1f]{1,160}\.(?:csv|xlsx)$).*"
    r"(?:小红书|笔记列表明细表|微信|公众号|图文分析|社媒月报|XHS|xiaohongshu|wechat|rednote|social.report)"
)
KEYS = {
    "平台": "platform",
    "渠道": "platform",
    "月份": "month",
    "统计月份": "month",
    "日期": "date",
    "数据日期": "date",
    "统计日期": "date",
    "截止日期": "cutoff",
    "统计截止日期": "cutoff",
    "发布时间": "published",
    "首次发布时间": "published",
    "发表时间": "published",
    "群发时间": "published",
    "发布日期": "published",
    "发表日期": "published",
    "群发日期": "published",
    "笔记标题": "title",
    "文章标题": "title",
    "图文标题": "title",
    "标题": "title",
    "热门笔记": "title",
    "热门文章": "title",
    "top content": "title",
    "粉丝总数": "Followers",
    "总粉丝数": "Followers",
    "累计粉丝数": "Followers",
    "总关注人数": "Followers",
    "累计关注人数": "Followers",
    "累积关注人数": "Followers",
    "关注人数总数": "Followers",
    "月新增粉丝": "New",
    "本月新增关注人数": "New",
    "观看量": "Views",
    "观看次数": "Views",
    "视频观看量": "Views",
    "阅读量": "Reads",
    "阅读次数": "Reads",
    "图文阅读次数": "Reads",
    "阅读(次)": "Reads",
    "点赞": "Likes",
    "点赞数": "Likes",
    "点赞次数": "Likes",
    "收藏": "Saves",
    "收藏数": "Saves",
    "分享": "Shares",
    "分享次数": "Shares",
    "分享转发次数": "Shares",
    "分享数": "Shares",
    "评论": "Comments",
    "评论数": "Comments",
    "涨粉": "Follows",
    "单篇涨粉": "Follows",
    "platform": "platform",
    "month": "month",
    "date": "date",
    "cutoff": "cutoff",
    "as of": "cutoff",
    "published": "published",
    "title": "title",
    "followers": "Followers",
    "views": "Views",
    "reads": "Reads",
    "likes": "Likes",
    "shares": "Shares",
    "comments": "Comments",
}


def platform(text):
    x = re.search(r"(?i)小红书|笔记列表明细表|xiaohongshu|rednote|xhs", text)
    w = re.search(r"(?i)公众号|微信|wechat|图文分析", text)
    return ("x" if x else "w") if bool(x) != bool(w) else ""


def date(value):
    value = str(value or "").strip()
    if re.fullmatch(r"[345]\d{4}(?:\.\d+)?", value):
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(value)))).isoformat()
    m = re.match(r"^(20\d\d)[年./-](\d{1,2})(?:[月./-](\d{1,2}))?(?:日|月|$|[ T])", value)
    if not m:
        return ""
    try:
        d = dt.date(int(m[1]), int(m[2]), int(m[3] or 1)).isoformat()
    except ValueError:
        return ""
    return d if m[3] else d[:7]


def cells(path, name):
    if name.lower().endswith(".xlsx"):
        yield from social_reports.spreadsheet(path)
        return
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    for row in csv.reader(io.StringIO(text), delimiter="\t" if "\t" in text[:256] else ","):
        yield dict(enumerate(row[:64]))


def read_table(path, name):
    if not FILE.match(name) or not 0 < path.stat().st_size <= 2_000_000:
        return []
    header, rows = {}, []
    for index, row in enumerate(cells(path, name)):
        if index > 20000:
            raise ValueError("oversize")
        if not header:
            keys = {c: KEYS[t.strip().lower()] for c, t in row.items() if t.strip().lower() in KEYS}
            if {"date", "published", "month"} & set(keys.values()) and {"Followers", "Reads", "Views"} & set(
                keys.values()
            ):
                if len(set(keys.values())) != len(keys):
                    raise ValueError("ambiguous headers")
                header = keys
            continue
        fields = {k: row[c].strip() for c, k in header.items() if row.get(c, "").strip()}
        if fields:
            fields["key"] = platform(fields.get("platform", name))
            rows.append(fields)
    return rows


def message(text):
    """Only an explicit, dated analytics block. Never turn it into a delivery receipt."""
    lines = text.replace("*", "").strip().splitlines()
    if (
        not lines
        or len(lines) > 32
        or re.search(r"(?i)草稿|例子|示例|预估|draft|example|forecast|预计|[?？]", text)
    ):
        return []
    header = re.fullmatch(r"(20\d\d[-年]\d{1,2}月?)\s*(小红书|公众号|微信|XHS|WeChat)\s*月报", lines[0], re.I)
    if not header:
        return []
    fields = {"month": header[1], "key": platform(header[2])}
    for line in lines[1:]:
        pair = re.split("[:：]", line.strip(), 1)
        key = KEYS.get(pair[0].lower().strip())
        if key in fields:
            return []
        if key and len(pair) == 2:
            fields[key] = pair[1].strip()
    return [fields]


def local_books(folder):
    """A per-workspace drop directory. Never follow links or discover files elsewhere."""
    if not folder.is_dir() or folder.is_symlink():
        return []
    out = []
    for p in folder.iterdir():
        if not p.is_symlink() and p.is_file() and FILE.match(p.name):
            stat = p.stat()
            if 0 < stat.st_size <= 2_000_000:
                out.append((stat.st_mtime_ns, stat.st_size, p.name))
    return sorted(out, reverse=True)[:32]


def candidates(rows, observed):
    """Follower totals and individual article metrics have independent cutoffs and provenance."""
    groups = {}
    for r in rows:
        k = r.get("key")
        if k not in mo.PLATFORMS:
            continue
        published, daily, month, cutoff = [date(r.get(t)) for t in ("published", "date", "month", "cutoff")]
        if any(r.get(t) and not date(r[t]) for t in ("published", "date", "month", "cutoff")):
            continue
        period = (month or published or daily)[:7]
        if (
            not period
            or period > observed[:7]
            or any(v > observed for v in (published, daily, cutoff))
            or (month and published and month[:7] != published[:7])
            or (cutoff and len(cutoff) != 10)
        ):
            continue
        # The last calendar day is inclusive only for an explicit end-of-day
        # report observed after the period closed. Keep the actual date.
        last = (dt.date.fromisoformat(mo.deadline(period)) - dt.timedelta(days=1)).isoformat()
        closed = (observed >= mo.deadline(period) and cutoff == last and bool(re.fullmatch(
            r"(?:20\d\d[年./-]\d{1,2}[月./-]\d{1,2}日?(?:[ T]23:59:59)?|[345]\d{4}(?:\.0+)?)",
            str(r.get("cutoff", "")).strip())))
        if r.get("Followers") and (daily or month):
            asof = cutoff or daily or observed
            if (
                daily
                and not cutoff
                and daily == asof
                and observed >= mo.deadline(period)
                and asof == (mo.first(mo.deadline(period)[:7]) - dt.timedelta(days=1)).isoformat()
            ):
                asof = mo.deadline(period)
            if period <= asof <= mo.deadline(period) or (month and not daily and not cutoff):
                try:
                    totals = mo.clean_fields({k + t: r[t] for t in ("Followers", "New") if r.get(t)})
                except ValueError:
                    pass
                else:
                    if closed:
                        totals[k + "AsOfClosed"] = cutoff
                    group = groups.setdefault((period, k, "AsOf"), [])
                    group.append((asof, 0, totals))
        primary = "Views" if k == "x" else "Reads"
        if not (r.get(primary) and (published or (r.get("title") and (month or daily)))):
            continue
        title = r.get("title", "")
        if title in (
            "合计",
            "总计",
            "汇总",
            "全部",
            "平均",
        ):
            continue
        through = cutoff or (daily if not published and not month else observed)
        if through < (published or period):
            continue
        try:
            values = mo.clean_fields(
                {
                    **{
                        k + t: r[t]
                        for t in (primary, "Likes", "Shares", "Comments", "Follows", "Saves")
                        if r.get(t)
                    },
                }
            )
        except ValueError:
            continue
        # An untitled leader is still the leader. Never substitute a lower-ranked named post.
        if title and not title.startswith(("=", "+", "-", "@")):
            try:
                values.update(mo.clean_fields({k + "Title": title}))
            except ValueError:
                pass
        if closed:
            values[k + "ThroughClosed"] = cutoff
        groups.setdefault((period, k, "Through"), []).append((through, values[k + primary], values))
    for (period, k, kind), items in groups.items():
        cutoff, _, values = max(items, key=lambda x: x[:2])
        yield period, k, kind, {**values, k + kind: cutoff}, len(items)


def combine(inputs, today, initial=None):
    picks, seen = initial or {}, {}
    for period, item in picks.items():
        for key, source in item["sources"].items():
            seen[period, key[0], key[1:]] = source["date"], source.get("stamp", 0)
    for stamp, observed, url, rows in inputs:
        for period, k, kind, values, count in candidates(rows, min(observed, today)):
            if period not in (today[:7], mo.previous(today[:7])):
                continue
            slot = (period, k, kind)
            rank = (values[k + kind], float(stamp))
            if rank <= seen.get(slot, ("", 0)):
                continue
            seen[slot] = rank
            item = picks.setdefault(period, dict(values={}, sources={}, url="", count=0))
            old = item["values"]
            for field in list(old):
                if field.startswith(k) and (field[1:] in ("Followers", "New", "AsOf", "AsOfClosed")) == (kind == "AsOf"):
                    del old[field]
            old.update(values)
            item["sources"][k + kind] = dict(count=count, date=rank[0], url=url, stamp=rank[1])
            if k + kind == "xThrough":
                item.update(url=url, count=count)
    return picks
