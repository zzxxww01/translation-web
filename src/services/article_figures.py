"""Repair newsletter figure groups when freezing a new automatic edition, never an editor save."""
from __future__ import annotations

from collections import Counter
import re
from urllib.parse import unquote

from bs4 import BeautifulSoup

_RAW = re.compile(
    r"https://substack-post-media\.s3\.amazonaws\.com/public/images/"
    r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})_(\d+)x(\d+)\.(?:png|jpe?g|webp|gif)", re.I
)
_CDN = re.compile(r"https://substackcdn\.com/image/fetch/[\w$,!.:-]+/(https%3A%2F%2F[\w%.-]+)", re.I)
_IMAGE = re.compile(r"!\[[^\[\]\n]*\]\((https://[^\s()]+)\)")
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")


def _identity(url):
    cdn = _CDN.fullmatch(url)
    return _RAW.fullmatch(unquote(cdn[1]) if cdn else url)


def restore(source, markdown):
    if not source.is_file() or source.is_symlink() or "![" not in markdown:
        return markdown
    groups = []
    smaller = {}
    doc = BeautifulSoup(source.read_bytes(), "lxml", from_encoding="utf-8")
    for figure in doc.select("div.body.markup figure"):
        group = []
        for image in figure.select("img"):
            src = image.get("src", "")
            match = _identity(src)
            if not match:
                break
            if (int(match[2]) * int(match[3]) > 24_000_000 and _CDN.fullmatch(src)
                    and re.search(r"[,/]w_1[0-9]{3},", src)):
                smaller[match[0]] = src
            group.append((match[0], src))
        else:
            if len(group) > 1:
                groups.append(group)
    if not groups and not smaller:
        return markdown
    used = Counter(m[0] for url in _IMAGE.findall(markdown) if (m := _identity(url)))
    occurrences = Counter(u for group in groups for u, _ in group)
    # An exact, unique lead frame is required. Never guess where an unanchored group belongs.
    extras = {group[0][0]: group[1:] for group in groups if used[group[0][0]] == 1
              and all(occurrences[url] == 1 for url, _ in group) and not any(used[url] for url, _ in group[1:])}
    fence = ""
    result = []
    for line in markdown.split("\n"):
        if marker := _FENCE.match(line):
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = ""
        if not fence and (image := _IMAGE.fullmatch(line.rstrip())) and (match := _identity(image[1])):
            if match[0] in smaller and image[1] == match[0]:
                line = line[:image.start(1)] + smaller[match[0]] + line[image.end(1):]
            for _, src in extras.get(match[0], []):
                line += "\n\n![](" + src + ")"
        result.append(line)
    return "\n".join(result)
