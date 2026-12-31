"""Calendar-month China social reports. All figures in both drafts are rendered from data."""

from __future__ import annotations

import datetime as dt
import html
import re

from src.services.social_intake import digest
from src.services.social_reports import ZONE as ZONE, day

MONTHS = "January February March April May June July August September October November December".split()
PLATFORMS = {"x": "Xiaohongshu (XHS)", "w": "WeChat"}
NUMBERS = {"Followers", "New", "Likes", "Shares", "Follows", "Comments"}
LABELS = {
    "x": {"Views": "views", "Likes": "likes", "Saves": "saves", "Comments": "comments"},
    "w": {"Reads": "reads", "Shares": "shares", "Likes": "likes", "Comments": "comments"},
}
SAFE = re.compile(r"(?i)https?://|[<>@]|xox[bap]-|password|token=|验证码|[\x00-\x1f]")


def first(period):
    return dt.date.fromisoformat(period + "-01")


def previous(period):
    return (first(period) - dt.timedelta(days=1)).isoformat()[:7]


def deadline(period):
    return (first(period) + dt.timedelta(days=32)).replace(day=1).isoformat()


def focus(today, start, sent):
    month = today[:7]
    last = previous(month)
    return last if last >= start and last not in sent else month


def name(period):
    return MONTHS[first(period).month - 1]


def receipts(messages, owner, verified=None):
    """Require a past month and a full two-section update from the connected owner to the configured DM."""
    out = {}
    for m in sorted(messages, key=lambda row: float(row["ts"])):
        if m.get("user") != owner or m.get("bot_id"):
            continue
        date = day(m["ts"])
        period = previous(date[:7])
        text = html.unescape(m.get("text", "")).strip()
        flat = text.replace("*", "")
        known = (verified or {}).get(m["ts"]) == digest(m["text"])
        if not known and not (
            re.search(r"(?i)\bsocial (?:media|channel)s? update for " + name(period) + r"\b", flat[:180])
            and re.search(r"(?i)\bTop Content\b", flat)
        ):
            continue
        if re.search(r"(?i)\bdraft\b|[<>]|xox[bap]-", text):
            continue
        sections = re.search(r"(?is)\bXiaohongshu\b(.+?)\bWeChat\b(.+)", flat)
        if not sections:
            continue
        totals = {}
        for key, section in zip(PLATFORMS, sections.groups()):
            match = re.search(r"(?i)\bFollowers:\s*([\d,]+)(?![\w.])", section)
            if match and re.fullmatch(r"\d{1,10}|\d{1,3}(,\d{3}){1,3}", match[1]):
                totals[key] = int(match[1].replace(",", ""))
        if len(totals) == 2:
            out[period] = dict(
                date=date,
                ts=m["ts"],
                body=text[:6000],
                followers=totals,
                rolling=bool(re.search("past 30 days", text, re.I)),
            )
    return out


def clean_fields(fields):
    out = {}
    for key, val in fields.items():
        if key in ("improvement", "plan", "xTitle", "wTitle"):
            if not isinstance(val, str) or not val.strip() or len(val) > 320 or SAFE.search(val):
                raise ValueError("Invalid text")
            out[key] = " ".join(val.split())
        elif (
            key[:1] in PLATFORMS
            and key[1:] in NUMBERS | set(LABELS[key[0]])
            and re.fullmatch(r"\d{1,10}|\d{1,3}(,\d{3}){1,3}", str(val))
        ):
            out[key] = int(str(val).replace(",", ""))
        else:
            raise ValueError("Invalid field")
    return out


def best(rows, period, observed):
    posts = [r for r in rows if r["date"][:7] == period and r["date"] <= observed and r.get("views")]
    if not posts:
        return {}
    winner = max(posts, key=lambda r: (r["views"], r["date"]))
    data = {"xTitle": winner["title"]}
    for key in ("views", "likes", "saves", "comments", "shares", "follows"):
        if winner.get(key) is not None:
            data["x" + key.title()] = winner[key]
    data = clean_fields(data)
    data["xThrough"] = observed
    return data


def change(total, base):
    if base is None:
        return ""
    delta = total - base
    percent = f", {100 * delta / base:+.1f}%" if base else ""
    return f" ({delta:+,} net{percent} vs. last update)" if delta else " (unchanged since last update)"


def label_date(date):
    return f"{name(date[:7])} {int(date[8:10])}"


def compose(period, data, baseline, events, today, note=None):
    missing, sections, counts, quick = [], [], {}, []
    active = today < deadline(period)
    for key, platform in PLATFORMS.items():
        bullets = []
        total = data.get(key + "Followers")
        prefix = "小红书" if key == "x" else "公众号"
        if total is not None:
            delta = change(total, baseline.get(key))
            observed = data.get(key + "AsOf")
            dated = observed and observed < deadline(period) and data.get(key + "AsOfClosed") != observed
            suffix = f" as of {label_date(observed)}" if dated else ""
            if dated and not active:
                missing.append(prefix + "月末粉丝总数")
            bullets.append(f"Followers: {total:,}{suffix}{delta}")
            quick.append(f"{platform}: {total:,} followers{suffix}{delta}")
            if key in baseline:
                counts[key] = total - baseline[key]
        else:
            missing.append(prefix + "粉丝总数")
        if key + "New" in data:
            bullets.append(f"New followers (platform count): {data[key + 'New']:,}")
        title = data.get(key + "Title")
        observed = data.get(key + "Through")
        partial = observed and observed < deadline(period) and data.get(key + "ThroughClosed") != observed
        primary = "xViews" if key == "x" else "wReads"
        if not title or primary not in data or partial:
            missing.append(prefix + ("热门笔记与观看量" if key == "x" else "热门文章与阅读量"))
        if title:
            label = (
                (
                    f"Most viewed in the export through {label_date(observed)}"
                    if key == "x"
                    else f"Top article as of {label_date(observed)}"
                )
                if partial
                else "Top Content"
            )
            bullets.append(f"{label}: {title}")
            labels = {**LABELS[key], "Shares": "shares", "Follows": "followers from this post"}
            values = []
            for field, unit in labels.items():
                if key + field not in data:
                    continue
                count = data[key + field]
                if count == 1:
                    unit = unit.removesuffix("s") if field != "Follows" else "follower from this post"
                values.append(f"{count:,} {unit}")
            if values:
                bullets.append("Performance: " + " | ".join(values))
        if bullets:
            sections.append(platform + "\n" + "\n".join("• " + line for line in bullets))
    if events:
        sections.append("Channel highlights\n" + "\n".join("• " + e["line"] for e in events))
    if len(counts) == 2:
        net = sum(counts.values())
        if all(v > 0 for v in counts.values()):
            fastest = max(counts, key=counts.get)
            line = f"Both accounts grew, adding a combined {net:,} net follows since the last update."
            if counts["w"] != counts["x"]:
                line += f" {PLATFORMS[fastest]} added more followers in absolute terms."
        else:
            line = f"The combined follower count changed by {net:+,} since the last update."
        if note:
            line += " " + note["insight"]
        sections.append("Overall: " + line)
    for field, heading in (("improvement", "Channel improvements"), ("plan", "Next step")):
        if data.get(field) and sections:
            sections.append(heading + ": " + data[field])
    intro = f"Hi Michelle! Here’s the social media update for {name(period)}:"
    if missing or active:
        intro = f"Hi Michelle! Here’s a progress update on our China social channels for {name(period)}:"
    return dict(
        body="\n\n".join([intro, *sections]) if sections else "",
        missing=missing,
        quick="Quick China socials update\n" + "\n".join(quick) if len(quick) == 2 else "",
    )
