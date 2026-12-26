"""Classify the text being translated from the opening Slack brief, never trigger a delivery."""
from __future__ import annotations

import re

_MARKUP = re.compile(r"<(?:@|!)[^>]+>|<https?://[^>]+>|https?://\S+|[*_`]", re.I)
_NEGATIVE = re.compile(r"(?:不要|不用|无需|不需要|取消|别)|\b(?:no|not|don['’]t|never|instead of)\b", re.I)
_QUOTE = re.compile(
    r"^(?:please\s+)?(?:qrt|qt|quote[ -](?:tweet|post)s?)\b|"
    r"\b(?:as (?:a )?|is a |can (?:we|you) |please )(?:qt|qrt|quote[ -](?:tweet|post))\b|"
    r"\bpost\s*(?:#?\d+|[a-z])?\s+quote[- ](?:tweets?|posts?)\b|"
    r"\b(?:qt|qrt)\s+(?:of|this|URL|rt)\b|"
    r"(?:引用转发|转发配文|转推文案|请转发|转发文案)", re.I,
)
_REPLY = re.compile(
    r"^(?:(?:please|can (?:we|you)|could (?:we|you))\s+)?reply(?:\s+(?:to|with)\b|[ :：]*$)|"
    r"^(?:[\w.-]+ ){1,3}reply[ :：]*$|(?:评论回复|回复文案|请回复|回复这条|^回复[：: ])", re.I,
)


def classify(kind, messages):
    """Explicit purpose wins over attachments. Don't infer an assignment from a later comment."""
    if kind == "文章":
        return "长文翻译"
    if not messages or kind not in ("帖子", "短讯"):
        return kind
    for msg in messages[:2]:
        # A request often sits one line below the subject or a quoted link.
        for line in (msg.get("text") or "")[:600].splitlines()[:3]:
            text = " ".join(_MARKUP.sub(lambda m: " URL " if "http" in m[0].lower() else " ", line).split())
            if not text or _NEGATIVE.search(text):
                continue
            if _REPLY.search(text):
                return "回复文案"
            if _QUOTE.search(text):
                return "转发配文"

    # Check the initial media batch, not screenshots added during review.
    media = set()
    for i, msg in enumerate(messages[:8]):
        attached = {(f.get("mimetype") or "").partition("/")[0] for f in msg.get("files") or []}
        if i and not attached:
            break
        media.update(attached)
    for mime, label in (("video", "视频配文"), ("audio", "音频配文"), ("image", "图文帖")):
        if mime in media:
            return label
    return "短讯" if kind == "短讯" else "文字帖"
