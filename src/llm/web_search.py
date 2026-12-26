"""Chatbot 联网回答：按模型别名找到能联网的官方 provider，用它自带的搜索工具回答。

- 官方 OpenAI：Responses API 的 web_search；官方 Gemini：Google 搜索工具。搜不搜由模型自己决定，
  不需要搜索的问题和普通回答一样快。
- 中转（RelayRouter）的模型没有搜索工具：同一个模型有官方路线就走官方搜，否则返回 None，
  调用方照常不联网回答并告诉用户。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .provider_adapter import get_provider_adapter


def supports_web_search(model_alias: str) -> bool:
    try:
        adapter = get_provider_adapter(model_alias)
    except ValueError:
        return False
    return bool(adapter.web_search_attempt_plan())


def generate_with_web_search(
    prompt: str,
    model_alias: str,
    timeout: int,
    *,
    total_timeout: int | None = None,
    task_fallback_models: tuple[str, ...] = (),
    result_metadata: Dict[str, Any] | None = None,
) -> Optional[Dict[str, Any]]:
    """返回 {"text", "sources"}；不支持联网时返回 None。所有搜索共用一次生成预算。"""
    adapter = get_provider_adapter(model_alias)
    if not adapter.web_search_attempt_plan():
        return None
    return adapter.generate_with_fallback(
        prompt,
        web_search=True,
        timeout=timeout,
        total_timeout=total_timeout if total_timeout is not None else timeout,
        task_fallback_models=task_fallback_models,
        result_metadata=result_metadata,
    )
