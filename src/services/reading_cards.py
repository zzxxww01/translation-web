"""Translate reading cards embedded in the polished version outside the paragraph editor.

Keep the frozen original, image labels, URLs and saved edits intact.
"""
from __future__ import annotations

import re
import time

from src.core.file_utils import read_json, write_json_atomic
from src.services import longform_repair as repair
from src.services.agent_translate import AgentRunError
from src.services.semianalysis import digest, slug_of

_LINK = re.compile(r"^#{2,6}[ \t]+\[([^\[\]\n]+)\]\((https://[^\s()]+)\)[ \t]*$", re.M)


def _targets(text):
    for m in _LINK.finditer(text):
        label = m[1]
        if (slug_of(m[2]) and len(label) <= 500 and not re.search(r"[\u3400-\u9fff]", label)
                and len(re.findall(r"[A-Za-z]{2,}(?:-[a-zA-Z]+)*", label)) >= 3 and re.search("[a-z]{2}", label)):
            yield m


def gaps(text):
    return [repair.Gap("linked_title", "", "", m[1], m[1], "", "", digest(m[1])) for m in _targets(text)]


def replace(text, values):
    changes = []
    for m, gap, value in zip(_targets(text), gaps(text), values, strict=True):
        checked = repair._check(gap, value, None)
        if re.search(r"[\[\]\r\n\x60*_<>]", checked):
            raise ValueError("Invalid linked heading")
        changes.append((m.start(1), m.end(1), checked))
    for start, end, value in reversed(changes):
        text = text[:start] + value + text[end:]
    return text


def _file(folder, token):
    return folder / "reading_cards" / (digest(token) + ".json")


def edition(folder, token, load):
    file = _file(folder, token)
    job = read_json(file) if file.exists() else {}
    if job.get("state") != "done" or not job.get("values"):
        return token, load

    def patched():
        text = load()
        if digest(text) != job["source"]:
            raise ValueError("The article changed")
        fixed = replace(text, job["values"])
        if digest(fixed) != job["result"]:
            raise ValueError("The repaired edition changed")
        return fixed

    return digest([token, job["result"]]), patched


def advance(folder, token, load, metadata, runner):
    """Cache checks per immutable edition, resume by run id and translate only missing labels."""
    path = _file(folder, token)
    job = read_json(path) if path.exists() else {}
    if job.get("state") in ("done", "attention") or job.get("after", 0) > time.time():
        return
    text = load()
    batch = gaps(text)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not batch:
        write_json_atomic(path, {"state": "done", "count": 0})
        return
    if job.get("source", digest(text)) != digest(text):
        return
    job.update(source=digest(text), count=len(batch))
    attempt = job.get("attempt", 1)
    client = runner()
    if not job.get("run"):
        job.update(run=repair.start(client, metadata(), batch, attempt), state="running")
    else:
        try:
            values = repair.parse(client, job["run"], batch, [])
            if values is None:
                return
            job.update(values=values, result=digest(replace(text, values)), state="done", model=repair.MODEL)
        except (AgentRunError, ValueError) as exc:
            if isinstance(exc, AgentRunError) and exc.status_code != 404:
                raise
            if attempt >= 3:
                job.update(state="attention")
            else:
                job.pop("run")
                job.update(state="retry", attempt=attempt + 1, after=time.time() + 60 * attempt)
    write_json_atomic(path, job, indent=None)
