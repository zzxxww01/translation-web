"""长文里「只有初译、没审校完」的章节（2026-12-15）。

四步法的反思 / 定点修订出错（常见是模型超时）时，章节会退回初译继续往下走，日志里是
`Section … degraded to draft translation`。这里按段落的审校记录把这些章节找出来，给工作台显示
「N 章只有初译」并一键重审（「继续翻译」会复用初译、只重跑这些章节的审校）。

- unreviewed：审校没跑完（出错 / 超时退回初译），重审就是补上该做的；
- manual_review：审校跑完了但仍有问题，留给人看，不算在「重审」里。
人工确认过、手动改过的段落不算。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from src.core.models import ParagraphStatus

# four_step_translator 出错退回初译时的 workflow_status（审校 / 修订 / 复核做到一半）
_INTERRUPTED = {"review_pending", "revision_pending", "verification_pending"}


def _paragraph_gap(paragraph) -> str | None:
    if paragraph.has_confirmed_translation() or paragraph.status == ParagraphStatus.MODIFIED:
        return None
    latest = paragraph.latest_translation(non_empty=True)
    if latest is None:
        return None  # 还没译，不是审校的问题
    if (latest.quality_review or {}).get("status") == "complete" or latest.quality_status == "passed":
        return None
    if latest.quality_status == "manual_review":
        return "manual_review"
    # 只认四步法审校中途出错时写下的状态；普通方法翻的、老项目的段落一直是默认的 unreviewed，不算
    return "unreviewed" if latest.quality_status in _INTERRUPTED else None


def review_gaps(sections: Iterable[Any]) -> Dict[str, Any]:
    unreviewed: List[Dict[str, Any]] = []
    manual: List[Dict[str, Any]] = []
    for section in sections:
        gaps = [_paragraph_gap(p) for p in section.paragraphs]
        item = {"section_id": section.section_id, "title": getattr(section, "title", "") or section.section_id}
        if "unreviewed" in gaps:
            unreviewed.append({**item, "paragraphs": gaps.count("unreviewed")})
        elif "manual_review" in gaps:
            manual.append({**item, "paragraphs": gaps.count("manual_review")})
    return {"unreviewed_sections": unreviewed, "manual_review_sections": manual}
