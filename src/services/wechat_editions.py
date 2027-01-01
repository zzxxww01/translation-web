"""Durable WeChat layouts. A revision is not ready until every occurrence has a verified image."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from src.core.file_utils import read_json, write_json_atomic
from src.core.project_export_service import ExportBlockedError
from src.services import wechat_images as pictures
from src.services.semianalysis import digest
from src.services.wechat_formatter import WechatFormatter

LAYOUT = 1
PICTURE = "/api/wechat/figures/"
# The preview and the clipboard use these same inline rules. Only trusted declarations survive.
STYLES = {
    "section": "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;"
               "font-size:16px;line-height:1.86;color:#282c30;overflow-wrap:anywhere;text-align:left",
    "h1": "font-size:23px;line-height:1.46;font-weight:700;margin:8px 4px 22px;color:#182f31",
    "h2": "margin:36px 4px 16px;padding:0 0 9px;border-bottom:2px solid #247164;"
          "font-size:20px;line-height:1.55;font-weight:700;color:#165d52",
    "h3": "margin:28px 4px 14px;padding-left:10px;border-left:3px solid #338475;"
          "font-size:18px;line-height:1.5;font-weight:650;color:#1b403b",
    "h4": "margin:22px 4px 12px;font-size:16px;line-height:1.6;font-weight:650;color:#165d52",
    "p": "margin:0 4px 19px;line-height:1.86;letter-spacing:.035em;font-size:16px",
    "blockquote": "border-left:3px solid #6a9e91;background:#f2f7f6;margin:20px 4px;padding:14px 12px 1px;color:#425b55",
    "strong": "font-weight:700;color:#172d2d",
    "a": "color:#196859;text-decoration:underline;overflow-wrap:anywhere",
    "li": "margin:7px 0;line-height:1.8",
    "ol": "margin:12px 6px 20px;padding-left:1.6em;list-style:decimal",
    "ul": "margin:12px 6px 20px;padding-left:1.6em;list-style:disc",
    "img": "display:block;max-width:100%;height:auto;margin:18px auto 10px",
    "table": "border-collapse:collapse;width:100%;font-size:14px;line-height:1.6;word-break:break-word",
    "th": "background:#eef6f3;padding:6px;border:1px solid #d7dfdc;text-align:left",
    "td": "padding:6px;border:1px solid #d7dfdc",
    "pre": "font-size:14px;white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f6f7;padding:12px",
    "code": "font-size:.92em;background:#f5f6f7;white-space:pre-wrap",
    "hr": "border:0;border-top:1px solid #d7dfdc;margin:26px 4px",
    "figcaption": "margin:5px 4px 22px;color:#697571;font-size:13px;text-align:center;line-height:1.6",
}
ALLOWED = set(STYLES) | {"br", "em", "b", "i", "del", "s", "sub", "sup", "thead", "tbody", "tr", "tfoot",
                         "figure", "span", "h5", "h6", "small", "u", "caption", "mark", "div"}


def layout(markdown):
    formatted = WechatFormatter().format(markdown, upload_images=False)
    soup = BeautifulSoup(formatted["html"], "html.parser")
    for tag in soup.find_all(True):
        name = tag.name
        if name not in ALLOWED:
            tag.unwrap()
            continue
        attrs = tag.attrs
        tag.attrs = {}
        if name == "img":
            tag["src"] = attrs.get("src", "")
            tag["alt"] = attrs.get("alt", "")
        if name == "a":
            link = attrs.get("href", "")
            # Some newsletter exports store a contact address without a URI scheme.
            if re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-zA-Z]{2,63}", link, re.ASCII):
                link = "mailto:" + link
            if urlsplit(link).scheme not in {"http", "https", "mailto"}:
                tag.unwrap()
                continue
            tag["href"] = link
        if name == "ol" and str(attrs.get("start", "")).isdigit():
            tag["start"] = attrs["start"]
        if name in ("td", "th"):
            for field in ("colspan", "rowspan"):
                if str(attrs.get(field, "")).isdigit():
                    tag[field] = attrs[field]
        if name in ("code", "section") and attrs.get("data-formula") in ("block", "inline") and attrs.get("data-latex"):
            tag["data-formula"] = attrs["data-formula"]
            tag["data-latex"] = attrs["data-latex"]
        if name in STYLES:
            tag["style"] = STYLES[name]
    for p in soup.find_all("p"):
        if p.find("img") and not p.get_text(strip=True):
            p["style"] = "margin:12px 0 6px"
            caption = p.find_next_sibling("p")
            if (caption and caption == p.find_next_sibling() and not caption.find("img")
                    and (caption.find("em") or caption.get_text(strip=True).startswith(("图源", "来源", "资料来源", "图：")))
                    and len(caption.get_text()) < 160):
                caption["style"] = STYLES["figcaption"]
    return soup


def _file(root, revision):
    return root / "editions" / (digest([LAYOUT, revision]) + ".json")


def lookup(root, revision):
    path = _file(root, revision)
    return read_json(path) if path.is_file() else {"state": "pending"}


def prepare(root: Path, pm, pid, revision, load):
    """Serial job owner, concurrent image downloads. Commit one complete revision atomically."""
    previous = lookup(root, revision)
    if previous["state"] == "ready":
        if (previous["version"] == digest([revision, previous["html"]])
                and all((root / "images" / name).is_file() and (root / "images" / name).stat().st_size
                        for name in previous["images"])):
            return
    if previous.get("after", 0) > time.time() or previous["state"] == "blocked":
        return
    path = _file(root, revision)
    progress = dict(state="preparing", total=0, processed=0)
    write_json_atomic(path, progress)
    try:
        soup = layout(load())
        tags = soup.find_all("img")
        urls = [t["src"] for t in tags]
        counts = Counter(urls)
        progress["total"] = len(tags)
        write_json_atomic(path, progress)
        found = {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {pool.submit(pictures.cache, root, pm, pid, src): src for src in set(urls)}
            for i, future in enumerate(as_completed(jobs)):
                src = jobs[future]
                if future.exception() is None:
                    found[src] = future.result()
                    progress["processed"] += counts[src]
                if i % 10 == 0:
                    write_json_atomic(path, progress)
        if len(found) != len(jobs):
            raise ValueError("Some figures are unavailable")
        names = [found[url] for url in urls]
        for tag, name in zip(tags, names):
            tag["src"] = PICTURE + name
            tag["width"], tag["height"] = pictures.size(pictures.asset(root, name))
        if not soup.get_text(strip=True) and not tags:
            raise ValueError("Empty edition")
        html = '<section style="' + STYLES["section"] + '">' + str(soup) + '</section>'
        write_json_atomic(path, dict(progress, state="ready", images=names, html=html,
                                     version=digest([revision, html])), indent=None)
    except ExportBlockedError:
        write_json_atomic(path, dict(progress, state="blocked"))
    except Exception as exc:
        failures = previous.get("failures", 0) + 1
        write_json_atomic(path, dict(progress, state="retry", failures=failures, reason=type(exc).__name__,
                                     after=time.time() + min(1800, 15 * 2 ** min(7, failures))))
