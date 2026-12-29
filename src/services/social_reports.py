"""Read only publication dates and titles from the owner's distribution reports."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from zipfile import ZipFile

from lxml import etree

from src.core.file_utils import write_json_atomic
from src.services.social_intake import digest

log = logging.getLogger(__name__)
ZONE = dt.timezone(dt.timedelta(hours=8))


def day(ts):
    return dt.datetime.fromtimestamp(float(ts), ZONE).date().isoformat()


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def notes(path):
    return [["小红书", r["date"], r["title"]] for r in note_metrics(path)]


def spreadsheet(path):
    """Read cell values only. No formulas, external links or macros."""
    if path.stat().st_size > 2_000_000:
        return []
    with ZipFile(path) as book:
        if len(book.infolist()) > 200 or sum(i.file_size for i in book.infolist()) > 12_000_000:
            return []

        def xml(part):
            parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
            root = etree.fromstring(book.read(part), parser)
            if root.getroottree().docinfo.doctype:
                raise ValueError("Unsupported XML")
            return root

        names = []
        if "xl/sharedStrings.xml" in book.namelist():
            names = ["".join(s.itertext()) for s in xml("xl/sharedStrings.xml").findall("{*}si")]
        sheet = xml("xl/worksheets/sheet1.xml")
        for row in sheet.iterfind(".//{*}row"):
            fields = {}
            for cell in row.findall("{*}c"):
                col = (cell.get("r") or "").rstrip("0123456789")
                if len(col) != 1 or cell.find("{*}f") is not None:
                    continue
                txt = "".join(cell.itertext()).strip()
                if cell.get("t") == "s":
                    txt = names[int(txt)] if txt.isdigit() and int(txt) < len(names) else ""
                fields[col] = txt.strip()
            yield fields


def note_metrics(path):
    """Use the exact XHS export schema. Ignore formulas, links and analytics. No external references."""
    out = []
    header = {}
    columns = {"观看量": "views", "点赞": "likes", "评论": "comments", "收藏": "saves", "涨粉": "follows", "分享": "shares"}
    for fields in spreadsheet(path):
        title = fields.get("A", "")
        published = fields.get("B", "")
        if not header:
            if title == "笔记标题" and published == "首次发布时间":
                header = fields
            continue
        if not title or len(title) > 100 or re.search(r"https?://|<@|mailto:|xox[bap]-", title, re.I):
            continue
        try:
            date = dt.datetime.strptime(published, "%Y年%m月%d日%H时%M分%S秒").replace(tzinfo=ZONE)
        except ValueError:
            continue
        if date.timestamp() <= time.time():
            metrics = {
                columns[label]: int(fields[col]) for col, label in header.items()
                if label in columns and re.fullmatch(r"[0-9]{1,10}", fields.get(col, ""))
            }
            out.append(dict(title=title, date=day(date.timestamp()), **metrics))
    return out


def wechat(text, ts):
    # An explicitly attributed top-performing article is covered on WeChat.
    # A translated PDF, draft, planned date or aggregate count cannot prove that.
    part = re.search(r"(?is)\bWeChat\b.{0,240}?\bTop Content:\*?\s*([^•\r\n]{5,160})", text)
    if not part:
        return []
    tail = text[part.end() :][:120]
    title = part[1].strip(" *")
    if not re.search(r"\b[\d,]+\s+reads\b", tail, re.I) or re.search(
        r"(?i)https?:|<@|mailto:|token=|password", title
    ):
        return []
    return [["公众号月报", day(ts), title]]


def refresh(inbox, folder, allowed, owner):
    """Import only new first-party reports in the configured conversations. No Slack writes."""
    config = read(folder / "retention.json")
    scope = {c for k, p in config.items() if k in allowed for c in p.get("reports", []) if c in allowed}
    if not scope:
        return False
    path = folder / "reports.json"
    saved = read(path)
    now = time.time()
    identity = digest([owner, sorted(scope)])
    previous = saved.get("watermark", 0) if saved.get("identity") == identity else 0
    if previous and saved.get("next", 0) > now:
        return False
    entries = saved.get("sources", {})
    changed = False
    failed = False
    start = min(p["since"] for k, p in config.items() if k in allowed and p.get("reports"))
    for c, m in inbox.db.publication_reports(scope, owner, start, previous):
        ts = m["ts"]
        slot = digest([c, ts])
        text = m.get("text") or ""
        files = [
            f
            for f in (m.get("files") or [])
            if re.fullmatch(
                r"笔记列表明细表(?:\s*\(\d+\))?\.xlsx", f.get("name") or f.get("title") or "", re.I
            )
            and re.fullmatch(r"F[A-Z0-9]{6,20}", f.get("id") or "")
            and 0 < (f.get("size") or 0) < 2_000_000
            and f.get("user", owner) == owner
        ]
        mark = digest([text, [(f["id"], f.get("updated")) for f in files]])
        if entries.get(slot, {}).get("mark") == mark:
            continue
        receipts = wechat(text, ts)
        try:
            if files:
                norm = inbox.normalize_message(c, m)
                known = {f["id"] for f in norm.get("files", [])}
                for f in files[:2]:
                    if f["id"] in known:
                        receipts.extend(notes(inbox.file(f["id"])[0]))
        except Exception as exc:
            failed = True
            log.warning("Publication report could not be read (%s)", type(exc).__name__)
            continue
        entries[slot] = {"mark": mark, "cid": c, "rows": receipts}
        changed = True
    write_json_atomic(
        path,
        {
            "next": now + (300 if failed else 600),
            "sources": entries,
            "identity": identity,
            "watermark": previous if failed else now,
        },
        indent=None,
    )
    return changed


def ledger(folder, allowed):
    saved = read(folder / "reports.json")
    return sorted(
        {
            tuple(r)
            for info in saved.get("sources", {}).values()
            if info["cid"] in allowed
            for r in info["rows"]
        }
    )
