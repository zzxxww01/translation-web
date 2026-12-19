"""Read-only stdin bridge for agents running in independent Python environments."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from src.core.glossary import GlossaryManager
from src.core.glossary_prompt import _is_polysemous_translation, _prose_only
from src.services.glossary_review import matches, review


def resolve(g, payload):
    from collections import Counter
    selected = Counter(matches(g.terms)(_prose_only(payload.get("source") or "")))
    terms = {}
    table = {}
    for t in g.terms:
        if t.original not in selected:
            continue
        zh = t.original if t.strategy.value == "preserve" else t.translation or t.original
        detail = zh
        if _is_polysemous_translation(zh, t.note or "") and t.strategy.value != "preserve":
            detail = "按语境选择一个译法，勿照抄整串。" + zh + " " + (t.note or "")
        terms[t.original] = {"zh": zh, "strategy": t.strategy.value, "note": t.note,
                             "count": selected[t.original], "aliases": t.aliases}
        for name in [t.original, *t.aliases]:
            table[name] = detail
    known = {s.casefold() for t in g.terms if t.status == "active" for s in [t.original, *t.aliases]}
    local = {k: v for k, v in payload.get("local", {}).items() if k.casefold() not in known}
    result = {"version": g.version, "terms": terms, "mapping": {**local, **table}}
    if payload.get("rows"):
        result["review"] = review(g, payload["rows"], short=payload.get("short", True))
    return result


if __name__ == "__main__":
    source = ROOT / "glossary"
    g = GlossaryManager(source).load_global()
    if not (source / "global_glossary_semi.json").is_file():
        raise RuntimeError("Missing central glossary")
    print(json.dumps(resolve(g, json.load(sys.stdin)), ensure_ascii=False))
