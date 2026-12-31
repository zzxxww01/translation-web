"""Grounded, reversible edits to a local translation. No approval or delivery operations."""
from __future__ import annotations

from collections import Counter
import re

from src.core.protected_terms import preserve_protected_terms, source_mentions_token
from src.services import review_editor, review_source, review_translation, social_changes
from src.services.proof_guard import defects, urls

_RULES = """
本次任务只是把明确要翻译的文字变成一份可审核复制的中文稿。绝不发布。
source 为正文，messages 为按时间排序的全串文本，i 为原始下标；source_msg 是原提取来源，
later 为提取后新增或编辑。只把明确针对这条正文的最后定稿、更正、撤回视为有效。
以原文为准，排期、谁先发、图表、图片、视频、外链内容、quote/repost 的转发对象与发帖动作不属于本稿。
原文没有的链接不要补，同事附带的参考或转发链接不能变成正文链接。保留原文正文中的每个网址及导语，
包括尾部导流。不要访问网址。不要把排期、对话、猜测或审核说明写入正文。旧提醒可能是误报。
自行计算数字、百分比、日期、金额和单位，注意中英文计数法、缩写、型号、话题标签和不同日期写法。
英文参数量 T 是万亿，B 是十亿；“cut by N×”可译为降至原来的 1/N。不要把这种等值换算误判为漏译。
保留原文中的 @账号，采用正文作者明确给出的修正。标记为待补链接的内部进度说明不可写入终稿。
核对核心事实、范围、语气、署名、否定、遗漏、标题主旨。原稿已对就保留，不做风格重写，尊重手改和标签。
清楚的修改、数字差异、语义偏差、缺失的正文链接、原文版本有更新且可确定都必须自行处理。
标题可以精炼但不能另造结论或提问；必要时改为贴合原文的简短标题。
对一般讨论、语气偏好、未提供图片、外部反馈、配图或发布事项不询问用户，不评判是否可以发布。
只有文本取舍确实不能从材料中确定，例如两版正文要求互斥且未解决，或同事明确要求撤稿、争议涉及立论事实，
才返回 decision。给出要用户选择的一句具体问题和 2 至 3 个简短中文选项，不得把机械核对推给用户。
evidence 为相关消息 i 下标数组，引用实际材料。所有说明必须用中文。仅返回 JSON。
"""
_EDIT = _RULES + """
你是校对编辑。逐项检查原稿与译文。edits 是对给定 body 的最少修改，每项 old 必须是 body 内逐字唯一的连续片段，
不要重叠，new 为完整替换内容，保留空行。确需增补时连同附近短语一起替换。无修改请用 []。
corrections 仅在 source 尚未纳入有明文依据的更正时使用，old 是 source 中唯一原文片段，
new 必须直接来自消息 i 的原文，不要为迁就译文而改原文。不要处理无关的反馈或已经落实的改动。
若 feedback 存在，请针对前一次未通过的原因重做，仍以本次提供的 body 为基准。
{"status":"ok 或 decision","edits":[{"old":"","new":""}],"corrections":[{"old":"","new":"","i":0}],
"title":"仅在必须改标题时填新的中文标题，尽量20字内，否则空字符串","note":"具体说明","question":"","options":[],"evidence":[0]}
"""
_VERIFY = _RULES + """
你是独立复核编辑，不默认相信先前结论。逐项检查给出的最终 body 和 title，重算数字与单位，
比对链接位置、导语和最终意思，确认整稿无遗漏且没有丢掉手动编辑。source 如已调整，
必须逐处核验其相对 original 的变化有明确的消息依据且未被后续推翻，否则要求重修。
若建议的决定只是发布事项、无实质冲突或能自行确定，请忽略它。若有可修正的问题用 repair，note 给出精确修法。
若已正确用 verified。若确有文本取舍需人工判断用 decision 并引用支持冲突的消息。不能把处理失败交给用户。
facts 表示数值/单位/语义和标题事实无误，complete 表示无遗漏或擅自增补，current 表示符合最新有效正文，
links 表示所有正文链接位置和内容正确。summary 一句话概括稿件主题，至多 55 字。note 用 45 字以内说明主要修正，不罗列数字或要求读者再检查。
changes 最多列四处相比 before 的实质修正，无修改时留空。
{"status":"verified 或 repair 或 decision","facts":true,"complete":true,"current":true,"links":true,
"summary":"","note":"","changes":[],"evidence":[0],"question":"","options":[]}
"""


def _messages(messages):
    return [dict(i=i, who=m.get("user_name", "")[:80], text=m.get("text") or "", time=m.get("ts"),
                 source_msg=bool(m.get("is_source")), later=bool(m.get("after_extraction")))
            for i, m in enumerate(messages)]


def _restore_links(source: str, body: str) -> str:
    """Restore missing destinations before a trailing tag block, then verify placement."""
    remaining = Counter(urls(body))
    missing = []
    for url in urls(source):
        if remaining[url]:
            remaining[url] -= 1
        else:
            missing.append(url)
    if not missing or +remaining:
        return body
    lines, tags = body.splitlines(), []
    while lines and (not lines[-1].strip() or re.fullmatch(r"(?:#[^\s#]+#?\s*)+", lines[-1].strip())):
        tags.insert(0, lines.pop())
    return "\n\n".join(part for part in ("\n".join(lines).rstrip(), "\n".join(missing),
                                           "\n".join(tags).strip()) if part)


def _apply(original, edits, messages=None):
    """Apply unique, disjoint patches to a single snapshot. Do not accept free-form replacement sources."""
    if not isinstance(edits, list):
        raise ValueError("修改必须是列表")
    replacements = []
    for change in edits:
        if not isinstance(change, dict):
            raise ValueError("修改项格式错误")
        old, new = change.get("old"), change.get("new")
        if not isinstance(old, str) or not old.strip() or not isinstance(new, str) or original.count(old) != 1:
            raise ValueError("请逐字引用能唯一定位的原稿片段")
        if old == new:
            continue
        if messages is not None:
            i = change.get("i")
            if type(i) is not int or not 0 <= i < len(messages):
                raise ValueError("更正没有可定位的来源")
            msg = messages[i]
            text = msg["text"]
            if not new.strip() or new not in text or not (
                (msg["source_msg"] and msg["later"]) or
                ((review_editor._CHANGE.search(text) or review_source._CORRECTION.search(text))
                 and (old in text or len(new) >= 12))
            ):
                raise ValueError("更正必须有明确消息依据")
        start = original.index(old)
        replacements.append((start, start+len(old), new))
    last = len(original)
    for start, end, new in sorted(replacements, reverse=True):
        if end > last:
            raise ValueError("修改项不得重叠")
        original = original[:start] + new + original[end:]
        last = start
    return original.strip()


def _citations(reply, messages):
    indices = reply.get("evidence") or []
    if not isinstance(indices, list):
        return []
    return list(dict.fromkeys(i for i in indices if type(i) is int and 0 <= i < len(messages)
                              and messages[i]["text"].strip()))[:6]


def _labels(values):
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(review_editor._line(t, 150) for t in values
                              if isinstance(t, str) and t.strip()))[:4]


def _decision(reply, messages):
    ids = _citations(reply, messages)
    question = review_editor._line(reply.get("question"), 180)
    choices = _labels(reply.get("options"))
    if not ids or len(choices) < 2 or not re.search("[一-鿿]", question):
        raise ValueError("决定缺少依据或选项")
    note = review_editor._line(reply.get("note"), 160)
    return dict(state="check", reason=question, progress="需要你决定", warnings=[question],
                proof=dict(status="decision", note=note, question=question, options=choices[:3]),
                editor=dict(summary=review_editor._line(reply.get("summary"), 150) or note,
                            focus=question, evidence=ids, findings=[]), assessed=True)


def _verified(row, source, body, title, reply, messages):
    note = review_editor._line(reply.get("note"), 801)
    summary = review_editor._line(reply.get("summary"), 301)
    if len(note) > 800:
        note = "已对照原文和讨论复核终稿。"
    if len(summary) > 300:
        summary = title
    if not re.search("[一-鿿]", note) or not re.search("[一-鿿]", summary):
        raise ValueError("缺少中文校对结论")
    change = (body, title, source) != (row["body"], row["title"], row["source"])
    old = {k: row.get(k) for k in ("source", "body", "title", "manual", "checks", "suggestion")} if change else None
    result = dict(status="verified", note=note, canUndo=change,
                  changes=_labels(reply.get("changes")) if change else [])
    return dict(proof=result, beforeProof=old, state="ready", progress="自动校对完成", reason=note,
                source=source, body=body, title=title, warnings=[], source_warnings=[], recheck=False,
                checks=["已复核正文、标题、数字和链接"], suggestion="", extract=False,
                editor=dict(summary=summary, focus="", evidence=_citations(reply, messages), findings=[]),
                assessed=True)


async def proofread(row, messages):
    """Make targeted repairs and independently check the exact candidate. Retry once with feedback."""
    original = row["source"]
    before = row["body"]
    # Older automated drafts may include the assignment in both texts. Keep the full
    # thread and row for the independent reviewer and undo, and check every real paragraph.
    if not row["manual"] and (row.get("social") or {}).get("completeOnly"):
        for message in messages:
            if message.get("is_source"):
                clean = social_changes.without_visual_note(original, message)
                if clean != original:
                    original = clean
                    before = social_changes.without_visual_note(before, message)
                    break
    rows = _messages(messages)
    base = _restore_links(original, before)
    data = dict(
        source=original,
        title=row["title"],
        body=base,
        messages=rows,
        warnings=row["warnings"],
        manual=row["manual"],
        alternative=row["suggestion"],
        brief=row["brief"],
    )
    options = {}
    if (row.get("social") or {}).get("completeOnly") and row.get("proofAttempts", 0) >= 2:
        options["model"] = "gpt-6.3-astra"
    for attempt in range(2):
        proposal = await review_editor._ask("slack", _EDIT, data, **options)
        try:
            if proposal.get("status") not in ("ok", "decision"):
                raise ValueError("缺少校对结果")
            source = _apply(original, proposal.get("corrections", []), rows)
            body = _apply(base, proposal.get("edits", []))
            body = preserve_protected_terms(source, _restore_links(source, body))
            title = proposal.get("title") or row["title"]
            if not isinstance(title, str) or not title.strip():
                raise ValueError("标题为空")
            if title != row["title"]:
                title = review_translation._title(title, body)
            issues = defects(source, before, body, title)
            for handle in ((row.get("social") or {}).get("amendments") or {}).get("handles", {}).values():
                if handle in source and not re.search(re.escape(handle) + r"(?![a-zA-Z0-9_])", body):
                    issues.append("保留作者更正后的账号 " + handle)
            if source_mentions_token(source) and not source_mentions_token(body):
                issues.append("未保留 token 术语")
            if issues and proposal["status"] != "decision":
                raise ValueError("；".join(issues))
            result = await review_editor._ask(
                "slack",
                _VERIFY,
                dict(
                    messages=rows,
                    original=original,
                    source=source,
                    before=before,
                    body=body,
                    before_title=row["title"],
                    title=title,
                    manual=row["manual"],
                    brief=row["brief"],
                    alternative=row["suggestion"],
                    question=proposal.get("question") or "",
                ),
                **options,
            )
            if result.get("status") == "decision":
                return _decision(result, rows)
            if (
                issues
                or result.get("status") != "verified"
                or not all(result.get(k) is True for k in ("facts", "current", "complete", "links"))
            ):
                raise ValueError(
                    "；".join(issues)
                    or review_editor._line(result.get("note"), 320)
                    or "请重新核对内容、数字和完整性"
                )
            return _verified(row, source, body, title, result, rows)
        except ValueError as exc:
            if attempt:
                raise
            data["feedback"] = str(exc)[:320]
    raise ValueError("自动校对未完成")
