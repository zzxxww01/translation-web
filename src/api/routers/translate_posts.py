"""
Translate post/title endpoints.
"""

import asyncio
import logging
import os
import re

from fastapi import APIRouter, Request

from src.config.timeout_config import TimeoutConfig
from src.core.post_hashtags import (
    append_xiaohongshu_hashtags,
    normalize_xiaohongshu_hashtags,
)
from src.core.protected_terms import preserve_protected_terms
from src.prompts import get_prompt_manager
from ..middleware import BadRequestException
from ..middleware.rate_limit import limiter
from ..utils.llm_errors import raise_llm_service_unavailable
from ..utils.glossary import build_glossary_context
from ..utils.concurrency import run_blocking, run_llm_blocking
from ..utils.json_utils import parse_llm_json_response, parse_title_json_response
from ..utils.llm_factory import generate_with_fallback
from .translate_models import (
    POST_OPTIMIZE_OPTIONS,
    GenerateTitleRequest,
    GenerateTitleResponse,
    PostHashtagRequest,
    PostHashtagResponse,
    PostOptimizeRequest,
    PostOptimizeResponse,
    PostTranslateRequest,
    PostTranslateResponse,
    resolve_post_optimize_instruction,
)


logger = logging.getLogger(__name__)

router = APIRouter()
prompt_manager = get_prompt_manager()


# BE-03：单次尝试超时与整体预算必须分开取值。两者相等时，第一次 attempt 卡满
# 就会被外层 wait_for 取消，config/llm_providers.yaml 里配置的多 key / 多模型
# 故障转移永远跑不到第二次。整体预算按「至少容纳 2-3 次尝试」取值。
# 注：更合适的归属地是 src/config/timeout_config.py，本次改动不拥有该文件，
# 先在调用侧收口，后续可整体上移。
# 整体预算必须**小于**前端 REQUEST_TIMEOUTS.POST_*（web/frontend/src/shared/
# constants.ts，当前 180s）：否则浏览器先断开，用户看不到服务端这条可读的 503，
# 而被放弃的线程还会继续占着线程池跑到预算耗尽。
_TIMEOUT_BUDGETS: dict[str, tuple[int, int]] = {
    # task_type: (单次尝试超时, 整体预算)
    # 精修使用 Neon，实测可能超过 60 秒；给单次请求更长时间，
    # 整体预算仍须严格早于前端 180 秒超时。整体预算要以 total_timeout 传给
    # adapter，否则它只按单次超时给整个调用（含重试）计时，外层 170 秒形同虚设。
    # 帖子翻译在 Gemini 4 Neon 上常要 40~55 秒，60 秒单次太紧。
    "post": (120, 170),
    "post_optimize": (120, 170),
    # Reasoning models can need more than 45s for eight constrained titles.
    # Keep enough total budget for a semantic rewrite, below the browser's 180s.
    "title_generate": (80, 170),
    "hashtag_generate": (45, 120),
}

# BE-02：历史记录内容/角色未做任何长度与内容约束就拼进 prompt，这里压平空白并截断，
# 防止调用方用超长内容放大一次 LLM 调用，或在历史块里伪造出新的「## 」小节标题。
_HISTORY_CONTENT_MAX_LENGTH = 300
_HISTORY_ROLE_MAX_LENGTH = 20

# BE-02：GenerateTitleRequest.instruction 目前没有 max_length（对比
# PostOptimizeRequest.instruction 为 1000），这里在路由层兜底。
_TITLE_INSTRUCTION_MAX_LENGTH = 1000

# BE-07：前端对三个快捷优化按钮只记录 `[readable]` 这类内部 id，原样注入历史等于没有信息。
# 这里在服务端单点还原成一行摘要（完整正文见 translate_models.POST_OPTIMIZE_OPTIONS，
# 只注入摘要而非全文，避免 3 轮历史把 prompt 撑爆；摘要表本身在 src.prompts.editing_options）。
from src.prompts.editing_options import history_option_summary
_OPTION_ID_RE = re.compile(r"\[(\w+)\]")


def _without_hashtags(text: str) -> str:
    """Explicit publishing option; never changes words inside URLs/code."""
    from src.core.post_hashtags import is_hashtag_only_line
    return "\n".join(line for line in text.splitlines() if not is_hashtag_only_line(line)).rstrip()


def _resolve_timeouts(task_type: str) -> tuple[int, int]:
    """返回 (单次尝试超时, 整体预算)；整体预算严格大于单次尝试超时。"""
    fallback = TimeoutConfig.get_timeout(task_type)
    return _TIMEOUT_BUDGETS.get(task_type, (fallback, fallback * 3))


@router.post("/generate/hashtags", response_model=PostHashtagResponse)
@limiter.limit("30/minute")
async def generate_hashtags(request: Request, body: PostHashtagRequest):
    """Generate content-specific Xiaohongshu hashtags without broad padding."""

    prompt = prompt_manager.get(
        "post_hashtags",
        content=body.content,
        translation=body.translation,
    )
    attempt_timeout_s, total_timeout_s = _resolve_timeouts("hashtag_generate")
    model_metadata: dict[str, object] = {}
    try:
        result = await asyncio.wait_for(
            run_llm_blocking(
                generate_with_fallback,
                prompt,
                task_type="title",
                timeout=attempt_timeout_s,
                total_timeout=total_timeout_s,
                model=body.model,
                result_metadata=model_metadata,
            ),
            timeout=total_timeout_s,
        )
        data = parse_llm_json_response(result)
        candidates = data.get("tags", []) if isinstance(data, dict) else []
        tags = normalize_xiaohongshu_hashtags(
            candidates if isinstance(candidates, list) else [],
            body.content,
            body.translation,
        )
        return PostHashtagResponse(
            tags=tags,
            model_used=model_metadata.get("model_used"),
            provider_used=model_metadata.get("provider_used"),
            real_model_used=model_metadata.get("real_model_used"),
            fallback_used=bool(model_metadata.get("fallback_used", False)),
        )
    except asyncio.TimeoutError as error:
        raise_llm_service_unavailable(
            operation="Hashtag generation",
            exc=error,
            timeout_s=total_timeout_s,
        )
    except Exception as error:
        raise_llm_service_unavailable(
            operation="Hashtag generation",
            exc=error,
            timeout_s=total_timeout_s,
        )


@router.post("/translate/post", response_model=PostTranslateResponse)
@limiter.limit("20/minute")
async def translate_post(request: Request, body: PostTranslateRequest):
    """Translate a post to Chinese."""
    if not body.content.strip():
        raise BadRequestException(detail="Content cannot be empty")

    # 公网环境禁用 custom_prompt（防止 prompt 注入）
    if body.custom_prompt:
        if not os.getenv("ALLOW_CUSTOM_PROMPTS", "false").lower() == "true":
            raise BadRequestException(detail="Custom prompts are not allowed in production")

    glossary_context = await run_blocking(build_glossary_context, body.content)

    if body.custom_prompt:
        # Substitute template slots once: source text containing {glossary} is data.
        values = {"content": body.content, "glossary": glossary_context}
        prompt = re.sub(r"\{(content|glossary)\}", lambda match: values[match[1]], body.custom_prompt)
    else:
        prompt = prompt_manager.get(
            "post_translation",
            text=body.content,
            dynamic_sections=glossary_context.strip() + ("\n本次发布规则：不输出任何话题标签。" if not body.include_hashtags else "") + ("\n采用中性转述文风，保留原文观点归属、程度和不确定性。" if not body.preserve_tone else ""),
        )

    attempt_timeout_s, total_timeout_s = _resolve_timeouts("post")
    # BE-06：try 只包住 LLM 调用本身，后处理失败不再被当成「LLM 服务不可用」。
    try:
        model_metadata: dict[str, object] = {}
        translation = await asyncio.wait_for(
            run_llm_blocking(
                generate_with_fallback,
                prompt,
                task_type="post",
                timeout=attempt_timeout_s,
                total_timeout=total_timeout_s,
                model=body.model,
                result_metadata=model_metadata,
            ),
            timeout=total_timeout_s,
        )
        # BE-05：上游返回 None / 空串时不能 200 返回空译文（这样写同时覆盖 None，
        # 避免 .strip() 抛 AttributeError 把内部错误文本回传出去）。
        if not (translation or "").strip():
            raise ValueError("LLM returned empty translation")
    except asyncio.TimeoutError as e:
        raise_llm_service_unavailable(operation="Translation", exc=e, timeout_s=total_timeout_s)
    except Exception as e:
        raise_llm_service_unavailable(operation="Translation", exc=e, timeout_s=total_timeout_s)

    translation = translation.strip()
    # BE-06：后处理只做 token 守卫与标签整理，出错时降级返回原始模型输出，
    # 不丢弃已经生成（且已付费）的译文。
    try:
        translation = preserve_protected_terms(body.content, translation)
        if body.include_hashtags:
            translation = append_xiaohongshu_hashtags(translation, body.content)
        else:
            translation = _without_hashtags(translation)
    except Exception:
        logger.exception("Post-processing failed for /translate/post; returning raw model output")
    from src.services.glossary_review import record
    await run_blocking(record, "post-Translate", [{"key": "post", "source": body.content, "text": translation}], None, True)
    return PostTranslateResponse(
        translation=translation,
        model_used=model_metadata.get("model_used"),
        provider_used=model_metadata.get("provider_used"),
        real_model_used=model_metadata.get("real_model_used"),
        fallback_used=bool(model_metadata.get("fallback_used", False)),
    )


@router.post("/translate/post/optimize", response_model=PostOptimizeResponse)
@limiter.limit("20/minute")
async def optimize_post_translation(request: Request, body: PostOptimizeRequest):
    """Optimize an existing translation."""
    if not body.current_translation.strip():
        raise BadRequestException(detail="Current translation cannot be empty")

    resolved_instruction = resolve_post_optimize_instruction(
        body.instruction, body.option_id
    )
    if not resolved_instruction:
        raise BadRequestException(
            detail="Either instruction or a valid option_id must be provided"
        )

    glossary_context = await run_blocking(
        build_glossary_context,
        body.original_text,
    )

    # C21:conversation_history 此前被前端发送、被校验,却从未注入 prompt(多轮优化上下文失效)。
    # 这里把最近几轮调整格式化为参考上下文传入。值里的花括号由 str.format 安全处理(不二次解析)。
    history_section = ""
    if body.conversation_history:
        _hist_lines = ["## 历史调整记录(供参考,理解用户连续优化的意图)"]
        for _item in list(body.conversation_history)[-3:]:
            if isinstance(_item, dict):
                _role = _item.get("role", "")
                _content = _item.get("content") or _item.get("instruction") or ""
            else:
                _role = getattr(_item, "role", "")
                _content = getattr(_item, "content", "") or getattr(_item, "instruction", "")
            # BE-02：压平空白并截断，防止超长历史放大调用成本或伪造小节标题。
            _content = " ".join(str(_content).split())[:_HISTORY_CONTENT_MAX_LENGTH]
            if not _content:
                continue
            # BE-07：把 `[readable]` 这类快捷选项 id 还原成一行可读摘要。
            _matched = _OPTION_ID_RE.fullmatch(_content)
            if _matched and _matched.group(1) in POST_OPTIMIZE_OPTIONS:
                _content = history_option_summary(_matched.group(1), _item.get("option_version") if isinstance(_item, dict) else None)
            _role = " ".join(str(_role).split())[:_HISTORY_ROLE_MAX_LENGTH] or "user"
            _hist_lines.append(f"- [{_role}] {_content}")
        if len(_hist_lines) > 1:
            history_section = "\n".join(_hist_lines)

    prompt = prompt_manager.get(
        "post_optimize",
        glossary_section=glossary_context.strip(),
        conversation_history_section=history_section,
        original_text=body.original_text,
        current_translation=body.current_translation,
        instruction=resolved_instruction + ("\n删除全部话题标签。" if body.include_hashtags is False else ""),
    )

    attempt_timeout_s, total_timeout_s = _resolve_timeouts("post_optimize")
    # BE-06：try 只包住 LLM 调用本身。
    try:
        model_metadata: dict[str, object] = {}
        optimized = await asyncio.wait_for(
            run_llm_blocking(
                generate_with_fallback,
                prompt,
                task_type="post_optimize",
                timeout=attempt_timeout_s,
                total_timeout=total_timeout_s,
                model=body.model,
                result_metadata=model_metadata,
            ),
            timeout=total_timeout_s,
        )
        # BE-05：上游返回 None / 空串时不能 200 返回空译文。
        if not (optimized or "").strip():
            raise ValueError("LLM returned empty optimized translation")
    except asyncio.TimeoutError as e:
        raise_llm_service_unavailable(operation="Optimization", exc=e, timeout_s=total_timeout_s)
    except Exception as e:
        raise_llm_service_unavailable(operation="Optimization", exc=e, timeout_s=total_timeout_s)

    optimized = optimized.strip()
    # BE-06：后处理失败时降级返回原始模型输出，不丢弃已生成的结果。
    try:
        optimized = preserve_protected_terms(body.original_text, optimized)
        # 优化路径不再自动补推荐标签：用户可能正是要求「去掉话题标签」，
        # 但已有标签的去重/去违禁词/截断仍需保留。
        if body.include_hashtags is False:
            optimized = _without_hashtags(optimized)
        else:
            optimized = append_xiaohongshu_hashtags(
                optimized, body.original_text, allow_recommend=body.include_hashtags is True
            )
    except Exception:
        logger.exception(
            "Post-processing failed for /translate/post/optimize; returning raw model output"
        )
    from src.services.glossary_review import record
    await run_blocking(record, "post-Optimize", [{"key": "post", "source": body.original_text, "text": optimized}], None, True)
    return PostOptimizeResponse(
        optimized_translation=optimized,
        model_used=model_metadata.get("model_used"),
        provider_used=model_metadata.get("provider_used"),
        real_model_used=model_metadata.get("real_model_used"),
        fallback_used=bool(model_metadata.get("fallback_used", False)),
    )


_TITLE_KEYS = (
    "suspense", "data", "counter_intuitive", "pain_point",
    "minimal", "contrast", "free_1", "free_2",
)
_TITLE_KEY_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _extract_title_map(result: object) -> dict[str, str]:
    """Keep only known, nonempty string titles; repair control-only key typos."""
    if not isinstance(result, str):
        return {}
    data = parse_title_json_response(result)
    if not isinstance(data, dict):
        return {}
    normalized: dict[str, str] = {}
    # Exact keys take precedence over repaired aliases, regardless of JSON order.
    for repair in (False, True):
        for key, value in data.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            canonical = _TITLE_KEY_CONTROLS.sub("", key) if repair else key
            if canonical not in _TITLE_KEYS or canonical in normalized:
                continue
            value = re.sub(r"(?<=\d)[\r\n]+(?=\d)", "", value)
            title = " ".join(value.split())
            # Relay line wrapping can split Chinese words or decimal numbers.
            # Remove only those artificial gaps; retain English word separators.
            title = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", title)
            title = re.sub(r"(?<=\d) +(?=[.,]\d)|(?<=\d[.,]) +(?=\d)", "", title)
            if title:
                normalized[canonical] = title
    return {key: normalized[key] for key in _TITLE_KEYS if key in normalized}


_TITLE_MAX_LENGTH = 20
# gemini-3.8-flash 下线后标题改走 Gemini 4 推理模型，默认思考深度下 8 个限字标题
# 常要 70~150 秒，单次 72 秒的传输期限内跑不完（504 DEADLINE_EXCEEDED）。
# 实测 low 档 12~30 秒、质量可用；非 Gemini 模型会忽略这个参数。
_TITLE_THINKING_LEVEL = "low"


class TitleValidationError(ValueError):
    """Safe title contract failure; never contains provider output."""


def _extract_titles(result: object) -> list[str]:
    return list(_extract_title_map(result).values())


async def _generate_valid_titles(
    prompt: str, *, model: str | None, attempt_timeout_s: float, deadline: float,
) -> tuple[list[str], dict[str, object]]:
    """One format repair plus one semantic rewrite, sharing a single deadline."""
    original_prompt = prompt
    format_repairs = length_repairs = 0
    required_keys: set[str] = set()
    for generation in range(3):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise asyncio.TimeoutError
        model_metadata: dict[str, object] = {}
        result = await run_llm_blocking(
            generate_with_fallback, prompt, task_type="title",
            timeout=min(attempt_timeout_s, remaining), total_timeout=remaining, model=model,
            result_metadata=model_metadata, thinking_level=_TITLE_THINKING_LEVEL,
        )
        titles = _extract_title_map(result)
        too_long = {key: len(value) for key, value in titles.items() if len(value) > _TITLE_MAX_LENGTH}
        missing = required_keys - titles.keys()
        if titles and not too_long and not missing:
            return list(titles.values()), model_metadata
        required_keys.update(titles)
        if too_long:
            if length_repairs:
                raise TitleValidationError("标题语义改写后仍超过20个Unicode字符；未返回不合规或截断的标题，请重试。")
            length_repairs += 1
        else:
            if format_repairs:
                raise TitleValidationError("标题JSON格式无效、为空或缺少待改写标题；格式纠错失败，请重试。")
            format_repairs += 1
        # Rebuild from source; malformed provider text is never an instruction.
        prompt = original_prompt + (
            "\n\n格式纠错及长度校验：只输出合法JSON对象，标题值必须是非空单行字符串。"
            "键名必须为：" + ", ".join(_TITLE_KEYS) + "。不得遗漏待改写的标题字段："
            + ", ".join(sorted(required_keys)) + "。字符串内特殊字符必须正确JSON转义。"
            "每个标题不得超过20个Unicode码点，中英文、数字、标点、空格、emoji均计数。"
            "根据以上原文进行语义改写，不能直接截断、删掉超长选项或捏造事实；"
            "保留品牌名、数字的小于/超过/约等限定、时间、对象和比较范围。"
            "可选取原文支持的较小事实角度，不得为缩短标题歪曲含义。"
            + ("上次超限字段及字数：" + str(too_long) if too_long else "上次格式无效或缺少字段。")
        )
    raise TitleValidationError("标题在有限纠错预算内仍未满足JSON完整性及20字符限制，请重试。")


@router.post("/generate/title", response_model=GenerateTitleResponse)
@limiter.limit("20/minute")
async def generate_title(request: Request, body: GenerateTitleRequest):
    """Generate up to eight validated title options from JSON."""
    if not body.content.strip():
        raise BadRequestException(detail="Content cannot be empty")

    # BE-02：instruction 在模型层没有长度上限，这里兜底拒绝超长指令，避免一次请求
    # 就把无上限文本灌进 prompt 放大 LLM 调用成本。
    if body.instruction and len(body.instruction) > _TITLE_INSTRUCTION_MAX_LENGTH:
        raise BadRequestException(
            detail=f"Instruction is too long (max {_TITLE_INSTRUCTION_MAX_LENGTH} characters)"
        )

    normalized_instruction = (
        (body.instruction or "").strip()
        or "在忠实内容的前提下，尽量更有吸引力、更有记忆点。"
    )
    prompt = prompt_manager.get(
        "post_title",
        content=body.content,
        instruction=normalized_instruction,
    )

    attempt_timeout_s, total_timeout_s = _resolve_timeouts("title_generate")
    # One outer budget covers initial generation, validation and format correction.
    deadline = asyncio.get_running_loop().time() + total_timeout_s
    try:
        titles, model_metadata = await asyncio.wait_for(
            _generate_valid_titles(
                prompt,
                model=body.model,
                attempt_timeout_s=attempt_timeout_s,
                deadline=deadline,
            ),
            timeout=total_timeout_s,
        )
        return GenerateTitleResponse(
            title="\n".join(titles),
            model_used=model_metadata.get("model_used"),
            provider_used=model_metadata.get("provider_used"),
            real_model_used=model_metadata.get("real_model_used"),
            fallback_used=bool(model_metadata.get("fallback_used", False)),
        )
    except TitleValidationError as e:
        from ..middleware import ServiceUnavailableException
        raise ServiceUnavailableException(detail=str(e), error_code="TITLE_VALIDATION_FAILED") from e
    except Exception as e:
        # A provider may fail before the request deadline. Do not claim that
        # the whole configured budget elapsed for an early upstream timeout.
        exhausted = asyncio.get_running_loop().time() >= deadline
        raise_llm_service_unavailable(
            operation="Title generation", exc=e,
            timeout_s=total_timeout_s if exhausted else None,
        )
