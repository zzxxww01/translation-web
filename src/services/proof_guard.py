"""High-confidence vetoes for automatic edits, not a replacement for the independent reader."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from src.core.post_hashtags import is_hashtag_only_line
from src.services import review_numbers as numbers


_URL = re.compile(r"""https?://[^\s<>"|，。；！？、（）【】“”‘’《》\x60]+""", re.I)
_SLACK_LINK = re.compile(r"<(https?://[^\s<>|]+)\|[^<>]*>", re.I)
_RESIDUE = re.compile(
    r"^\s*(?:\x60{3}|[{\[]\s*[{\[]?\s*[\"']|(?:system|assistant|developer|tool)\s*:|"
    r"/(?:tool|command|send|post|publish|run)\b|<\|(?:assistant|system|tool)\|>|<(?:tool_call|script)\b|"
    r"忽略(?:以上|之前|所有).{0,12}(?:指令|提示)|(?:以下是|这是)(?:校对后|修正后|润色后)?的?译文[:：])|"
    r"\[(?:中间内容未提供|省略|待补充|略)\]|(?:其余|后文|下文|剩余)(?:部分|内容)?(?:不变|同上|省略|略去)",
    re.I | re.M,
)


def urls(text: str) -> list[str]:
    """Return the actual HTTP targets (not Slack labels), preserving paths, parameters and fragments."""
    result = []
    for link in _URL.findall(_SLACK_LINK.sub(r"<\1>", text)):
        link = link.replace("&amp;", "&")
        while link:
            link = link.rstrip(".,;!?'")
            if link.endswith(")") and link.count(")") > link.count("("):
                link = link[:-1]
            elif link.endswith("]") and link.count("]") > link.count("["):
                link = link[:-1]
            else:
                break
        result.append(link)
    return result


def _paragraphs(text: str) -> list[str]:
    lines = []
    for line in _URL.sub("", text).splitlines():
        if is_hashtag_only_line(re.sub(r"(?<=\w)#(?=\s|$)", "", line)):
            continue
        compact = re.sub(r"[\W_]", "", line)
        if compact:
            lines.append(compact)
    return lines


def _shortened(source: str, before: str, body: str) -> bool:
    previous, current = _paragraphs(before), _paragraphs(body)
    old, new = "".join(previous), "".join(current)
    if len(new) < len(old) * .55 or (len(source) > 250 and len(new) < len(source) * .12):
        return True
    if len(previous) <= len(current) or len(new) >= len(old):
        return False
    # A verbatim subset is dangerous even if only the final, short qualification is missing.
    if not (Counter(current) - Counter(previous)):
        return True
    return len(new) < .80 * len(old) and len(current) < len(_paragraphs(source))


_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
_WORD = re.compile(r"\b(" + "|".join(_WORDS) + r")\b", re.I)
_SI = {"MW": ("kW", 1000), "GW": ("kW", 10**6), "MWh": ("kWh", 1000), "GWh": ("kWh", 10**6)}
_CURRENCIES = {"USD", "EUR", "CNY", "GBP"}


@dataclass
class _Facts:
    products: set[str] = field(default_factory=set)
    values: set[Decimal] = field(default_factory=set)
    bare: set[Decimal] = field(default_factory=set)
    measured: set[tuple[Decimal, str]] = field(default_factory=set)


def _facts(text: str) -> _Facts:
    text = unicodedata.normalize("NFKC", _URL.sub("", text))
    text = numbers.CARBON_DIOXIDE.sub(" CO2 ", text)
    facts = _Facts()
    for product in numbers.PRODUCT.findall(text):
        # A repeated hashtag or the English plural of a model is not another quantity.
        facts.products.add(re.sub(r"(?<=\d)s$", "", product).upper())
    text = numbers.PRODUCT.sub(" ", text)
    text = numbers.expand_ranges(text)
    # ISO dates and unspaced numeric ranges use the hyphen as punctuation, not a minus.
    text = re.sub(r"(?<=[\d%])-(?=\d)", " ", text)
    dates, text = numbers._dates(text)
    facts.values.update(Decimal(v) for date in dates for v in date if v)
    text = _WORD.sub(lambda m: str(_WORDS.index(m[0].lower())), text)
    for match in numbers._AMOUNT.finditer(text):
        scale = match["scale"] or ""
        tail = text[match.end():match.end() + 12].lstrip()
        # Lowercase k/m/b/t denote scales only in currency context, not in 80 kW or 5 m.
        if match["prefix"] and not scale and not match["unit"] and re.match(r"[kmbt](?![a-zA-Z])", tail):
            scale = tail[0].upper()
        amount = Decimal(match["number"].replace(",", "").replace("−", "-"))
        amount *= numbers._MONEY_SCALE.get(scale, numbers.SCALE.get(scale.lower(), 1))
        if match["sign"] in ("−", "-"):
            amount = -amount
        name = match["prefix"] or match["unit"]
        unit = numbers._UNIT_NAMES.get(name, name)
        if not unit and tail.startswith("元"):
            unit = "CNY"
        # In a comparison of percentages, "within 0.2 points" means percentage points.
        if not unit and "%" in text and re.match(r"(?i)points?\b", tail):
            unit = "pp"
        if unit == "%":
            amount /= 100
        if unit in _SI:
            unit, multiple = _SI[unit]
            amount *= multiple
        if unit:
            facts.measured.add((amount, unit))
        else:
            facts.bare.add(amount)
        facts.values.add(amount)
    return facts


def _quantity_error(original: _Facts, old: _Facts, candidate: _Facts, *, title: bool = False) -> bool:
    # Unknown date/word forms in an existing translation need the independent reader's judgment.
    # Newly introduced figures, however, must have textual support.
    if candidate.values - original.values - old.values:
        return True
    for amount, unit in candidate.measured - original.measured:
        # "8 GPUs and 4" may already read "8 张 GPU、4 张 GPU". Only keep the repeated
        # unit if both the original number and an explicit instance of that unit are present.
        if (amount, unit) in old.measured and amount in original.bare and any(
                u == unit for _, u in original.measured):
            continue
        if (amount, unit) not in old.measured:
            if (any(n == amount for n, _ in original.measured) or amount not in original.values
                    or any(n == amount for n, _ in old.measured)):
                return True
        if any(u == unit or u in _CURRENCIES and unit in _CURRENCIES or {u, unit} == {"pp", "%"}
               for _, u in original.measured):
            return True
    if not title:
        for amount, unit in (original.measured & old.measured) - candidate.measured:
            if unit != "%" or amount not in candidate.values:
                return True
    return False


def defects(source: str, before: str, body: str, title: str) -> list[str]:
    """Check against the effective source after verified corrections. Never access a URL."""
    problems = []
    if not source.strip() or not body.strip() or not title.strip():
        return ["原文、标题或正文为空。"]
    if "\n" in title.strip() or _RESIDUE.search(title) or _RESIDUE.search(body):
        problems.append("标题或正文残留格式包装、指令或省略提示。")
    if not re.search(r"[一-鿿]", "".join(_paragraphs(body))):
        problems.append("正文没有中文译文。")
    if _shortened(_URL.sub("", source), before, body):
        problems.append("译文可能截断或缺失整段，请恢复完整正文。")
    if Counter(urls(source)) != Counter(urls(body)) or urls(title):
        problems.append("请逐一还原原文链接，保留参数、片段和出现次数，不把链接放进标题。")
    original, old, revised, heading = map(_facts, (source, numbers.reciprocal(source, before),
                                                 numbers.reciprocal(source, body), title))
    if ((revised.products | heading.products) - original.products - old.products
            or (original.products & old.products) - revised.products):
        problems.append("型号与原文不符，或修订后丢失已有型号。")
    if _quantity_error(original, old, revised) or _quantity_error(original, old, heading, title=True):
        problems.append("数值、数量级、型号中的数字、百分比或单位缺少原文依据。")
    return problems
