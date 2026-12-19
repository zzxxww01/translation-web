"""Deterministic terminology checks. Suggestions never edit stored text."""
from collections import Counter, defaultdict
from functools import lru_cache
import json
import logging
import re

from src.core.glossary_prompt import _prose_only, _term_word_pattern, _is_polysemous_translation

log = logging.getLogger(__name__)
# Only known alternatives may be changed in bulk. Power and energy are distinct.
VARIANTS = {
    "MW": r"(?<![千吉])兆瓦(?![·• ]*小?时)", "GW": r"(?:千兆瓦|吉瓦)(?![·• ]*小?时)",
    "MWh": r"(?<!千)兆瓦[·• ]*小?时", "GWh": r"(?:千兆瓦|吉瓦)[·• ]*小?时",
    "capex": "资本支出", "opex": "运营支出", "Texas": "得克萨斯州",
    "ARR": "年化经常性收入|年度经常性营收", "SK Hynix": "SK海力士",
}
WORD = re.compile(r"(?<![\w-])(?:[A-Z][A-Z0-9-]{2,18}|[A-Z][a-z]{1,12}[A-Z][A-Za-z0-9-]{1,20})(?![\w-])")


@lru_cache(maxsize=16)
def _index(names):
    table = defaultdict(list)
    for key, aliases, company in names:
        for word in [key, *aliases]:
            if not word:
                continue
            pattern = _term_word_pattern(word) or re.compile(re.escape(word), re.I)
            table[word[0].lower()].append((key,pattern))
            if company and word.isupper() and len(word) >= 5:
                table[word[0].lower()].append((key,_term_word_pattern(word.capitalize()) or pattern))
    starts = re.compile(r"(?<![A-Za-z])[" + re.escape("".join(table)) + "]",re.I) if table else re.compile("(?!)")
    return starts, table


def matches(terms):
    names = tuple((t.original, tuple(t.aliases), "company" in t.tags)
                  for t in terms if t.status == "active")
    pattern, lookup = _index(names)

    def find(text):
        end = 0
        for m in pattern.finditer(text):
            if m.start() < end:
                continue
            best = None
            for key, exact in lookup.get(m[0].lower(), ()):
                hit = exact.match(text, m.start())
                if hit and hit.end() > end:
                    best, end = key, hit.end()
            if best:
                yield best
    return find


def review(glossary, rows, short=False):
    terms = {t.original: t for t in glossary.terms if t.status == "active"}
    find = matches(terms.values())
    seen = set()
    result = []
    for row in rows:
        text = row["text"]
        if not text.strip():
            continue
        visible = _prose_only(text)
        keys = list(dict.fromkeys(find(_prose_only(row["source"]))))
        edits, hints = [], []
        for key in keys:
            term = terms[key]
            expected = term.translation or key
            strategy = term.strategy.value
            if strategy == "preserve":
                expected = key
            if _is_polysemous_translation(expected, term.note or "") and strategy != "preserve":
                if expected in visible:
                    hints.append(f"{key} 需按语境选择一个译法")
                continue
            alt = VARIANTS.get(key)
            if alt and not re.search(alt, expected):
                for m in re.finditer(alt, visible):
                    start, end = m.span()
                    replacement = expected
                    if key in ("MW", "GW", "MWh", "GWh"):
                        suffix = re.match(r"[（(]" + key + r"s?[）)]", visible[end:])
                        if suffix:
                            end += len(suffix.group())
                        if re.search(key + r"[（(]$", visible[:start]):
                            continue
                        if start and re.match(r"[\d一-鿿]", text[start - 1]):
                            replacement = " " + replacement
                        if re.match(r"[\d一-鿿]", text[end:end + 1]):
                            replacement += " "
                    edits.append((start, end, replacement, key))
            if key in ("MW", "GW", "MWh", "GWh") and re.search(
                re.escape(key) + r"[（(](?:" + alt + r")[）)]", visible
            ):
                hints.append(f"{key} 已含单位，请核对重复括注")
            if any(e[3] == key for e in edits):
                continue
            if strategy == "preserve":
                if not re.search(r"(?<![A-Za-z])" + re.escape(key) + r"s?(?![A-Za-z])", visible):
                    hints.append(f"{key} 应保留原文，请核对")
            elif strategy in ("first_annotate", "preserve_annotate") and not short and key not in seen:
                if not (expected in visible and key in visible):
                    hints.append(f"{key} 首次出现请核对括注「{expected}」")
            elif expected not in visible and re.search(r"(?<![a-zA-Z])"+re.escape(key)+r"(?![a-zA-Z])",visible):
                hints.append(f"{key} 建议写作「{expected}」")
        seen.update(keys)
        if edits or hints:
            after = text
            limit = len(text)
            for start, end, replacement, _ in sorted(edits, reverse=True):
                if end <= limit:
                    after = after[:start] + replacement + after[end:]
                    limit = start
            result.append({"key": row["key"], "after": after,
                           "issues": list(dict.fromkeys([f"{text[a:b]} → {v.strip()}" for a,b,v,_ in edits] + hints))})
    return {"version": glossary.version, "matched": len(seen), "rows": result}


def record(stage, rows, project=None, short=False):
    """Keep audit failures independent of successful paid generations."""
    try:
        from src.core.glossary import GlossaryManager
        gm = GlossaryManager()
        glossary = gm.load_merged(project) if project else gm.load_global()
        audit = review(glossary, rows, short)
        log.info("terminology stage=%s v=%s matched=%s flagged=%s", stage,
                 audit["version"], audit["matched"], len(audit["rows"]))
        return {**audit, "rows": [r["key"] for r in audit["rows"]]}
    except Exception:
        log.exception("Glossary audit failed in %s", stage)
        return {"error": "术语检查失败，请重新检查"}


def candidates(gm, glossary):
    known = {s.casefold(): t for t in glossary.terms for s in [t.original, *t.aliases]}
    by_doc = defaultdict(dict)
    spellings = {}
    def collect(doc, title, text, entries):
        source = _prose_only(text)
        found = {m[0]: m.start() for m in WORD.finditer(source)}
        folded = source.casefold()
        for word, value in entries:
            pos = folded.find(word.casefold())
            if pos >= 0:
                found[word] = pos
        values = {k.casefold(): v for k,v in entries}
        for word, pos in found.items():
            k = word.casefold()
            if k in ("www", "https", "http", "utc", "usd", "pdf", "html", "url"):
                continue
            value = values.get(k)
            if k in known and (not value or value == (known[k].translation or known[k].original)):
                continue
            spellings.setdefault(k, word)
            by_doc[k][doc] = (title, source[max(0,pos-42):pos+len(word)+52].strip(), value)
    def load(p):
        return json.loads(p.read_text(encoding="utf-8-sig"))
    skipped = 0
    for path in gm.projects_path.glob("*/meta.json"):
        try:
            meta = load(path)
            if meta.get("variant_of"):
                continue
            pid = meta.get("primary_target") or path.parent.name
            root = gm._resolve_project_dir(pid)
            terms = [(t.original, t.translation or t.original) for t in gm.load_project(pid).terms if t.status == "active"]
            source = "\n".join(p.get("source", "") for f in root.glob("sections/*/meta.json")
                              for p in load(f)["paragraphs"] if p.get("element_type") != "image")
            collect(pid, meta["title"], source, terms)
        except (ValueError, OSError, KeyError, TypeError):
            skipped += 1
    for path in (gm.projects_path.parent / "data/post_drafts").glob("*.json"):
        try:
            state = load(path)["state"]
            if state.get("versions"):
                collect(path.stem, state.get("selectedTitle") or state["originalText"][:40], state["originalText"], [])
        except (ValueError, OSError, KeyError, TypeError):
            skipped += 1
    items = []
    for k, docs in by_doc.items():
        if len(docs) < 2 or k in glossary.decisions:
            continue
        translations = Counter(v[2] for v in docs.values() if v[2])
        items.append({"original": spellings[k], "count": len(docs),
                      "global_name": known[k].original if k in known else "",
                      "translations": dict(translations.most_common()), "examples": list(docs.values())[:4]})
    return {"items": sorted(items, key=lambda r: (-r["count"], r["original"])), "skipped": skipped}


def audit_saved(pm, target, section_id, paragraph_id, text):
    try:
        section = pm.get_section(target, section_id)
        source = section.title if not paragraph_id else next(
            p.source for p in section.paragraphs if p.id == paragraph_id)
        return record("edit", [{"key": paragraph_id or "title", "source": source, "text": text}], target)
    except Exception:
        log.exception("Could not load saved text for review")
