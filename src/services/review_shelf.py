"""Owner-scoped, read-only copies of earlier editions. Never enter the publication queue."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

from src.core.file_utils import read_json
from src.services import wechat_editions as editions
from src.services.review_actions import require
from src.services.semianalysis import digest, slug_of, timestamp

_REVISION = re.compile(r"[a-f0-9]{32}")


def _index(desk):
    if desk is None:
        return
    folder = desk.path / "delivery" / "shelf"
    path = folder / "index.json"
    if not path.is_file() or path.is_symlink() or folder.is_symlink():
        return
    seen = set()
    for item in read_json(path):
        if not isinstance(item, dict):
            continue
        rev, key = item.get("revision"), item.get("project")
        slug = slug_of(item.get("url", ""))
        if (not slug or not isinstance(rev, str) or not _REVISION.fullmatch(rev)
                or key != "archive-" + digest(slug) or key in seen or not item.get("title")):
            continue
        source = folder / (rev + ".md")
        if source.is_file() and not source.is_symlink():
            seen.add(key)
            yield key, rev, item, source


def _verified(path, rev):
    text = path.read_text(encoding="utf-8")
    require(digest(text) == rev)
    return text


def resolve(desk, project, key, output):
    require(key == project)
    for current, rev, item, path in _index(desk):
        if current == key and rev == output:
            text = _verified(path, rev)
            return rev, lambda: text
    raise KeyError(key)


def _stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


@lru_cache(maxsize=256)
def _summary(root, rev, path, source_stamp, layout_stamp, describe):
    # Polling the workbench must not load all archived HTML every few seconds.
    # Explicit preview and copy resolve membership and content again, without this cache.
    if digest(path.read_text(encoding="utf-8")) != rev:
        return None
    edition = editions.lookup(root, rev)
    if (edition.get("state") == "ready" and edition.get("version") == digest([rev, edition["html"]])
            and edition["total"] == len(edition["images"])):
        return describe(edition)


def rows(desk, root: Path, describe):
    result = []
    for key, rev, item, path in _index(desk):
        try:
            layout = _summary(root, rev, path, _stamp(path), _stamp(editions._file(root, rev)), describe)
            if not layout or layout["imageCount"] != item.get("images"):
                continue
        except (KeyError, ValueError, OSError):
            continue
        output = dict(kind="article", state="ready", project=key, key=rev, imageCount=layout["imageCount"],
                      label=item.get("label") or "历史译稿", message="审核公众号图文")
        result.append(dict(id=key, version=rev, kind="article", title=item["title"], state="open",
                           originalTitle=item.get("originalTitle", ""), draft="", direct=False, historyOnly=True,
                           author="SemiAnalysis", conversation="历史长文", resolvedBy="", note=output["label"],
                           postedAt=timestamp(item.get("date")), url=item["url"], production=[output],
                           archiveLayout=layout))
    return result
