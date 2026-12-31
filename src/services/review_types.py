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
_DM_REPLY = re.compile(
    r"^(?:(?:please|can (?:we|you)|could (?:we|you))\s+)?reply (?:to|via|in|by) "
    r"(?:(?:a|the|this|that|my|their|his|her) )?(?:dms?|direct messages?|private messages?)\b|"
    r"^(?:请|麻烦)?(?:帮我|帮忙)?(?:回(?:复)?(?:这条|这封|一下)?私信|私信回复)", re.I,
)
_REPLY = re.compile(
    r"^(?:(?:please|can (?:we|you)|could (?:we|you))\s+)?reply(?:\s+(?:to|with)\b|[ :：]*$)|"
    r"^(?:[\w.-]+ ){1,3}reply[ :：]*$|(?:评论回复|回复文案|请回复|回复这条|^回复[：: ])", re.I,
)


_TOPICS = (
    ("数据中心与能源", re.compile(r"数据中心|电力|电网|发电|供电|用电|电价|光伏|机房|园区|能源|datacenter|data center|\bgrid\b|solar|electricity", re.I)),
    ("推理与评测", re.compile(r"推理|评测|榜|每瓦|实测|吞吐|性价比|每秒|inference|throughput|benchmark|gdpx|tilert|agentx|vllm|tok/s|flashinfer|sglang", re.I)),
    ("芯片与供应链", re.compile(r"芯片|封装|制程|晶圆|设备|模组|铜箔|存储|显存|内存|英特尔|英伟达|台积电|半导体|芯片设计|光模块|rubin|nvidia|blackwell|gpu|tpu|serdes|cerebras|hbm|chips?|wafer|tsmc|dram", re.I)),
    ("模型与应用", re.compile(r"模型|智能体|编程|语音|额度|订阅|应用|\bAI\b|GPT|Claude|Astra|Gemini|Anthropic|OpenAI|DeepSeek|Kimi|agent|Perplexity", re.I)),
)


def social_topic(title, source):
    for text in (title or "", (source or "")[:680]):
        for label, pattern in _TOPICS:
            if pattern.search(text):
                return label
    return "行业与公司"


def classify(kind, messages):
    """Explicit purpose wins over attachments. Don't infer an assignment from a later comment."""
    if kind == "文章":
        return "长文翻译"
    if not messages or kind not in ("帖子", "短讯"):
        return kind
    # Explicit team posting rosters are operational reminders. Keep their translations
    # accessible without placing a list of colleagues in the public-copy batch.
    opening = messages[0].get("text") or ""
    if (len(messages) == 1 and not messages[0].get("files") and not re.search(
            r"(?im)^\s*(?:post|copy|tweet|caption|文案|帖文)\s*[:：]|https?://", opening)
            and len(set(re.findall(r"<@([A-Z0-9]+)(?:\|[^>]*)?>", opening))) > 1
            and re.search(r"\b(?:on|in) the list\b.{0,60}\b(?:have not|haven['’]t) posted\b"
                          r".{0,70}\bneed your posts\b", opening, re.I | re.S)):
        return "内部提醒"
    for msg in messages[:2]:
        # A request often sits one line below the subject or a quoted link.
        for line in (msg.get("text") or "")[:600].splitlines()[:3]:
            text = " ".join(_MARKUP.sub(lambda m: " URL " if "http" in m[0].lower() else " ", line).split())
            if not text or _NEGATIVE.search(text):
                continue
            if _DM_REPLY.search(text):
                return "私信回复"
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
