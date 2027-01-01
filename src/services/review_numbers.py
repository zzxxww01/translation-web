"""Conservative local evidence for the editor. The model must also agree."""
from __future__ import annotations

import re
from calendar import monthrange
from collections import Counter
from decimal import Decimal


# Compare the formula independently so a stray quantity of 2 cannot replace it.
CARBON_DIOXIDE = re.compile(r"(?<![A-Za-z0-9_])CO[2₂](?![A-Za-z0-9_])|二氧化碳")


# A product code such as AB123 in "AB123 chips" is not a quantity of 123 chips.
PRODUCT = re.compile(
    r"(?<![A-Za-z0-9_-])(?!(?:USD|GBP|CNY|EUR|RMB)\d)"
    r"[A-Za-z][A-Za-z_-]*[0-9][A-Za-z0-9_-]*(?![A-Za-z0-9_-]|\.\d)"
)


# Amounts keep their currency. Power, energy, capacity, percentages and points
# remain distinct. Only unambiguous counts and unit names are mapped.
_UNITS = {
    "USD": ("$", "US$", "USD", "美元"), "CNY": ("元人民币", "人民币", "CNY", "RMB"),
    "EUR": ("欧元", "€", "EUR"), "GBP": ("£", "英镑", "GBP"),
    "%": ("percent", "%", "％"), "pp": ("percentage points", "percentage point", "个百分点", "百分点"),
    "kW": ("千瓦", "kW"), "MW": ("兆瓦", "MW"), "GW": ("吉瓦", "GW"),
    "kWh": ("千瓦时", "kWh"), "MWh": ("兆瓦时", "MWh"), "GWh": ("吉瓦时", "GWh"),
    "GPU": ("GPUs", "GPU", "张 GPU", "张GPU", "块 GPU", "块GPU"),
    "chip": ("chip", "chips", "颗芯片", "块芯片"),
}
_UNIT_NAMES = {name: unit for unit, names in _UNITS.items() for name in names}
_SUFFIXES = "|".join(re.escape(s) for s in sorted(_UNIT_NAMES, key=len, reverse=True))
SCALE = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12,
         "万": 10**4, "亿": 10**8, "万亿": 10**12, "千": 10**3, "百万": 10**6, "千万": 10**7}
_MONEY_SCALE = {"K": 10**3, "M": 10**6, "B": 10**9, "T": 10**12}
_AMOUNT = re.compile(
    r"(?:(?<![A-Za-z])(?P<sign>[+−-]?)(?P<prefix>US\$|\$|USD|CNY|RMB|EUR|GBP|€|£)[ \t]*)?"
    r"(?P<number>[+−-]?\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:[ \t]*(?P<scale>(?i:thousand|million|billion|trillion)(?![a-zA-Z])|"
    r"[KMBT](?![a-zA-Z])|万亿|亿|万|百万|千万|千(?!瓦)))?"
    rf"(?:[ \t]*(?P<unit>{_SUFFIXES}|[kKMGT][Bb](?:/s)?|TW(?:h)?)(?![a-zA-Z]))?"
)


_ENDPOINT = r"\d+(?:,\d{3})*(?:\.\d+)?"
_BILLIONS = re.compile(
    rf"(?<![a-zA-Z0-9_])(?P<price>(?:US\$|\$|USD|CNY|RMB|EUR|GBP|€|£)[ \t]*[+−-]?{_ENDPOINT})"
    r"[ \t]*(?i:bn)(?![a-zA-Z0-9_])"
)
_SEPARATOR = r"[ \t]*[-–—~～至到][ \t]*"
_RANGE = re.compile(
    r"(?<![a-zA-Z0-9_.$€£+\-−])(?:"
    rf"(?P<money>US\$|\$|USD|CNY|RMB|EUR|GBP|€|£)[ \t]*(?P<lo>{_ENDPOINT})"
    rf"{_SEPARATOR}(?:(?P=money)[ \t]*)?(?P<hi>{_ENDPOINT})"
    rf"|(?P<a>\+?{_ENDPOINT})(?:[ \t]*(?P<first>[%％]|美元|人民币|欧元|英镑))?"
    rf"{_SEPARATOR}(?P<b>{_ENDPOINT})[ \t]*(?P<unit>[%％]|美元|人民币|欧元|英镑)"
    r")(?![a-zA-Z0-9_%％]|[.,]\d|[ \t]*[万亿千百])"
)


def expand_ranges(text: str) -> str:
    """Normalize explicit currency scales and nonnegative ranges for comparison only."""
    def expand(m):
        if prefix := m["money"]:
            return f"{prefix}{m['lo']} ~ {prefix}{m['hi']}"
        unit = m["unit"].replace("％", "%")
        if m["first"] and m["first"].replace("％", "%") != unit:
            return m[0]
        return f"{m['a']}{unit} ~ {m['b']}{unit}"

    return _BILLIONS.sub(r"\g<price> billion", _RANGE.sub(expand, text))


def reciprocal(source: str, body: str) -> str:
    """Map a supported reduction by N× to a Chinese fraction without inventing a new 1."""
    factors = Counter(re.findall(
        r"(?i)\b(?:cuts?|reduces?|reduced|shrinks?|decreases?)\b[^.!?\n]{0,100}?\bby\s+([2-9]\d*|1\d+)\s*[×x](?![a-z0-9])",
        source,
    ))

    def replace(m):
        n = m[2]
        if not factors[n]:
            return m[0]
        factors[n] -= 1
        return m[1] + n + "×"

    return re.sub(r"((?:降至|降低到|降到|缩小至|减少至|缩减为|降为)[^。！？\n]{0,24}?)(?<![\d.])1\s*/\s*(\d+)(?![\d.])", replace, body)


def _amounts(text: str):
    text = expand_ranges(text)
    for match in _AMOUNT.finditer(text):
        prefix, unit, scale = match["prefix"], match["unit"], match["scale"]
        if bool(prefix) == bool(unit) or (not prefix and scale in _MONEY_SCALE):
            yield None  # Missing or competing units never establish equivalence.
            continue
        if prefix and not scale and re.match("[a-zA-Z]", text[match.end():match.end() + 1]):
            yield None
            continue
        multiplier = _MONEY_SCALE.get(scale, SCALE.get((scale or "").lower(), 1))
        value = Decimal(match["number"].replace(",", "").replace("−", "-")) * multiplier
        if match["sign"] in ("−", "-"):
            value = -value
        yield value, _UNIT_NAMES.get(prefix or unit, unit)


def unit_conflict(source: str, body: str) -> bool:
    """Catch changed units even when the existing bare-number check is silent."""
    def units(text: str) -> Counter:
        return Counter(filter(None, _amounts(PRODUCT.sub(" ", text))))

    return units(source) != units(body)


_MONTHS = "January February March April May June July August September October November December".split()
_MONTH = {name.lower(): n for n, month in enumerate(_MONTHS, 1) for name in (month, month[:3])}
_MONTH["sept"] = 9
_YEAR = r"(?:19|20)\d\d"
_DATE = re.compile(
    rf"(?<![A-Za-z0-9$])(?P<month>{'|'.join(_MONTH)})\b\.?"
    rf"(?:[ \t]+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b)?"
    rf"(?:,?[ \t]+(?P<year>{_YEAR})\b)?"
    rf"|(?<![\d.])(?:(?P<cy>{_YEAR})\s*年\s*)?(?P<cm>\d{{1,2}})\s*月"
    rf"(?:\s*(?P<cd>\d{{1,2}})\s*[日号])?"
    rf"|(?<![A-Za-z0-9$])(?P<plain_year>{_YEAR})(?=\s*年|\b)", re.I,
)
_MONTH_CONTEXT = re.compile(
    r"\b(?:in|by|from|until|through|as of|during|since|last|next|this|late|early|mid)[ \t-]+$", re.I,
)


def _dates(text: str):
    dates = []

    def capture(m):
        if m["plain_year"]:
            before = text[max(0, m.start() - 20):m.start()]
            if not (_MONTH_CONTEXT.search(before) or re.match(r"\s*年", text[m.end():m.end() + 5])):
                return m[0]
            year, month, day = int(m["plain_year"]), 0, 0
        else:
            year = int(m["year"] or m["cy"] or 0)
            day = int(m["day"] or m["cd"] or 0)
            if m["month"]:
                # In particular, never treat "may rise" or "May we?" as May.
                if not (year or day or _MONTH_CONTEXT.search(text[max(0, m.start() - 20):m.start()])):
                    return m[0]
                month = _MONTH[m["month"].lower()]
            else:
                month = int(m["cm"])
            if not 1 <= month <= 12 or day > monthrange(year or 2000, month)[1]:
                return m[0]
        dates.append((year, month, day))
        return " "

    remaining = _DATE.sub(capture, text)
    return dates, remaining


def equivalent(source: str, body: str) -> bool:
    """Compare dates separately so a time phrase can move to the start in Chinese."""
    dates, original = _dates(source)
    translated_dates, translated = _dates(body)
    if dates != translated_dates:
        return False
    values = list(_amounts(original))
    return None not in values and values == list(_amounts(translated))
