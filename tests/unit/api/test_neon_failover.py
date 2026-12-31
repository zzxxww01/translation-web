"""Exercise the production task defaults and real adapter, without network calls."""
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from google.genai.errors import ClientError, ServerError

from src.api.utils import llm_factory
from src.llm import execution_context, provider_adapter
from src.llm.config_loader import ConfigLoader
from src.llm.gemini import GeminiProvider
from src.llm.openai_official import OpenAIOfficialProvider
from src.llm.errors import (
    LLMConfigurationError,
    LLMDeadlineExceededError,
    LLMRequestCancelledError,
    LLMTimeoutError,
    LLMUpstreamUnavailableError,
)

NEON = "gemini-4-neon"
HYDROGEN = "gemini-4-hydrogen"
OPENAI = "gpt-6.3-astra"


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.delenv("GEMINI_BACKUP_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    loader = ConfigLoader(str(Path(__file__).resolve().parents[3] / "config/llm_providers.yaml"))
    monkeypatch.setattr("src.llm.config_loader.get_config_loader", lambda: loader)
    monkeypatch.setattr(provider_adapter, "get_config_loader", lambda: loader)
    provider_adapter.get_provider_adapter.cache_clear()
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(execution_context, "time", SimpleNamespace(
        monotonic=lambda: clock.now, sleep=lambda s: setattr(clock, "now", clock.now + s)))
    state = SimpleNamespace(calls=[], error=None, elapsed=0.0, fail_backup=False,
                            loader=loader, hydrogen_error=None, use_full_budget=False)

    def generate_once(self, *, attempt, timeout, **kwargs):
        model = attempt.model_name
        state.calls.append((model, timeout))
        if model == NEON and state.error:
            clock.now += timeout if state.use_full_budget else state.elapsed
            raise state.error
        if model == HYDROGEN and state.hydrogen_error:
            clock.now += timeout if state.use_full_budget else 0
            raise state.hydrogen_error
        if state.fail_backup:
            raise LLMUpstreamUnavailableError("backup unavailable")
        return "ok"

    monkeypatch.setattr(GeminiProvider, "_generate_once", generate_once)
    yield state
    provider_adapter.get_provider_adapter.cache_clear()


@pytest.fixture
def three_routes(transport, monkeypatch):
    transport.loader.load().providers["openai-official"].api_keys[0].key = "test-only"
    transport.status = 200

    def reply(request):
        body = json.loads(request.content)
        transport.calls.append((body["model"], request.extensions["timeout"]["read"]))
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert body["store"] is False
        assert body["messages"] == [{"role": "user", "content": "test"}]
        if transport.status != 200:
            return httpx.Response(transport.status, json={"error": {"message": "unavailable"}})
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 0, "model": OPENAI,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "third"},
                         "finish_reason": "stop"}],
        })

    monkeypatch.setattr(OpenAIOfficialProvider, "_build_http_client",
                        lambda self: httpx.Client(transport=httpx.MockTransport(reply)))
    return transport


def run(task="post", **kwargs):
    return llm_factory.generate_with_fallback("test", task_type=task, timeout=120, total_timeout=170, **kwargs)


@pytest.mark.parametrize("task", ["post", "post_optimize", "slack"])
@pytest.mark.parametrize("error", [TimeoutError("read timeout"),
                                   ServerError(504, {"error": {"message": "Deadline expired"}})])
def test_first_transient_failure_switches_model_with_remaining_budget(transport, task, error):
    transport.error, transport.elapsed = error, 120
    metadata = {}
    before = provider_adapter.get_fallback_stats()
    assert run(task, result_metadata=metadata) == "ok"
    assert [model for model, _ in transport.calls] == [NEON, HYDROGEN]
    assert 49 <= transport.calls[1][1] <= 50
    assert metadata["fallback_used"] and metadata["attempt"] == 2
    assert metadata["model_used"] == HYDROGEN
    assert metadata["provider_used"] == "gemini-official"
    after = provider_adapter.get_fallback_stats()
    assert after["fallback_triggered"] == before["fallback_triggered"] + 1
    assert after["total_requests"] == before["total_requests"] + 1


def test_success_does_not_call_backup(transport):
    assert run() == "ok"
    assert transport.calls == [(NEON, 120)]


def test_explicit_selection_isolated_even_after_default_request(transport):
    assert run() == "ok"
    transport.calls.clear()
    transport.error = LLMTimeoutError("read timeout")
    with pytest.raises(LLMTimeoutError):
        run(model=NEON)
    assert [m for m, _ in transport.calls] == [NEON, NEON]


@pytest.mark.parametrize("error", [provider_adapter.LLMNonRetryableError("invalid argument"),
                                   LLMConfigurationError("SDK must support request timeout"),
                                   LLMRequestCancelledError("cancelled")])
def test_no_new_request_after_permanent_error_or_cancellation(transport, error):
    transport.error = error
    with pytest.raises(type(error)):
        run()
    assert len(transport.calls) == 1


@pytest.mark.parametrize("code", [400, 401, 403])
def test_sdk_client_errors_do_not_switch_model(transport, code):
    transport.error = ClientError(code, {"error": {"message": "Permission denied"}})
    with pytest.raises(ClientError):
        run()
    assert len(transport.calls) == 1


def test_expired_deadline_suppresses_backup(transport):
    transport.error, transport.elapsed = LLMTimeoutError("timeout"), 170
    with pytest.raises(LLMDeadlineExceededError):
        run()
    assert len(transport.calls) == 1


def test_missing_openai_key_keeps_two_attempts(transport):
    transport.error, transport.fail_backup = LLMTimeoutError("timeout"), True
    with pytest.raises(LLMUpstreamUnavailableError, match="backup unavailable"):
        run()
    assert [m for m, _ in transport.calls] == [NEON, HYDROGEN]


@pytest.mark.parametrize("task", ["post", "post_optimize", "slack", "chat"])
def test_two_timeouts_leave_time_for_official_openai(three_routes, task):
    state = three_routes
    state.error = TimeoutError("read timeout")
    state.hydrogen_error = ServerError(504, {"error": {"message": "Deadline expired"}})
    state.use_full_budget = True
    meta = {}
    assert run(task, result_metadata=meta) == "third"
    assert [m for m, _ in state.calls] == [NEON, HYDROGEN, OPENAI]
    assert state.calls[0][1] == 70
    assert 45 <= state.calls[1][1] <= 50 and state.calls[2][1] >= 45
    assert sum(t for _, t in state.calls) + 1.5 <= 170
    assert meta == {"model_used": OPENAI, "real_model_used": OPENAI,
                    "provider_used": "openai-official", "fallback_used": True, "attempt": 3}


def test_success_on_either_gemini_never_calls_openai(three_routes):
    assert run() == "ok"
    three_routes.error = LLMTimeoutError("timeout")
    assert run() == "ok"
    assert [m for m, _ in three_routes.calls] == [NEON, NEON, HYDROGEN]


@pytest.mark.parametrize("error", [ClientError(403, {"error": {"message": "Forbidden"}}),
                                   LLMRequestCancelledError("cancelled")])
def test_permanent_second_error_or_cancellation_stops_chain(three_routes, error):
    three_routes.error = LLMTimeoutError("timeout")
    three_routes.hydrogen_error = error
    with pytest.raises(type(error)):
        run()
    assert [m for m, _ in three_routes.calls] == [NEON, HYDROGEN]


def test_failed_openai_does_not_restart_chain(three_routes):
    three_routes.error = three_routes.hydrogen_error = LLMUpstreamUnavailableError("503")
    three_routes.status = 503
    with pytest.raises(LLMUpstreamUnavailableError, match="Official OpenAI"):
        run()
    assert [m for m, _ in three_routes.calls] == [NEON, HYDROGEN, OPENAI]


def batch_service(*, profile="default", override=None, scope="all"):
    from src.core.model_config import ModelConfig
    from src.services.batch_translation_service import BatchTranslationService

    service = BatchTranslationService.__new__(BatchTranslationService)
    service.llm = llm_factory.create_llm_provider(provider=override or HYDROGEN)
    service.user_model_override = override
    service.model_scope = scope
    service.model_profile = profile
    service.model_config = ModelConfig()
    service._phase_provider_cache = {}
    return service


@pytest.mark.parametrize("phase,profile,first,second", [
    ("phase0_prescan", "default", HYDROGEN, NEON),
    ("phase1_draft", "default", HYDROGEN, NEON),
    ("phase2_refine", "default", HYDROGEN, NEON),
    ("phase3_review", "default", NEON, HYDROGEN),
    ("phase1_draft", "premium", NEON, HYDROGEN),
    ("phase3_review", "fast", HYDROGEN, NEON),
])
def test_longform_preserves_phase_primary_and_shares_deadline(three_routes, phase, profile, first, second):
    state = three_routes
    state.error = state.hydrogen_error = TimeoutError("read timeout")
    state.use_full_budget = True
    service = batch_service(profile=profile)
    provider = service._get_provider_for_phase(phase)
    assert service._get_provider_for_phase(phase) is provider
    meta = {}
    assert provider.generate("test", result_metadata=meta) == "third"
    assert [m for m, _ in state.calls] == [first, second, OPENAI]
    assert meta["attempt"] == 3 and meta["model_used"] == OPENAI
    review = phase == "phase2_refine"
    assert sum(t for _, t in state.calls) + 1.5 <= (360 if review else 120)
    assert all(t > 20 for _, t in state.calls)
    if review:
        assert state.calls[0][1] == 180


def test_longform_same_model_draft_pin_is_isolated_from_other_phases(three_routes):
    service = batch_service(override=HYDROGEN, scope="draft")
    draft = service._get_provider_for_phase("phase1_draft")
    auto = service._get_provider_for_phase("phase0_prescan")
    three_routes.hydrogen_error = LLMTimeoutError("timeout")
    assert auto.generate("test") == "ok"
    assert auto._route_fingerprint != draft._route_fingerprint
    with pytest.raises(LLMTimeoutError):
        draft.generate("test")
    assert [m for m, _ in three_routes.calls] == [HYDROGEN, NEON, HYDROGEN, HYDROGEN]


def test_longform_dependency_keeps_explicit_and_other_task_providers_isolated(three_routes):
    from src.api.dependencies import get_longform_llm_provider, get_analysis_llm_provider

    llm_factory.get_llm_provider.cache_clear()
    try:
        auto = get_longform_llm_provider()
        pinned = llm_factory.get_llm_provider(HYDROGEN)
        analysis = get_analysis_llm_provider()
        assert analysis is not pinned
        three_routes.hydrogen_error = LLMTimeoutError("timeout")
        assert auto.generate("test") == "ok"
        assert analysis.generate("test") == "ok"
        with pytest.raises(LLMTimeoutError):
            pinned.generate("test")
        assert [m for m, _ in three_routes.calls] == [HYDROGEN, NEON, HYDROGEN, NEON, HYDROGEN, HYDROGEN]
    finally:
        llm_factory.get_llm_provider.cache_clear()


def test_search_uses_one_transport_per_model_and_keeps_sources(three_routes, monkeypatch):
    calls = []
    def fail(**kwargs):
        calls.append(kwargs["model"])
        raise TimeoutError("read timeout")

    client = SimpleNamespace(models=SimpleNamespace(generate_content=fail))
    monkeypatch.setattr(GeminiProvider, "_get_client", lambda *args: client)
    monkeypatch.setattr(GeminiProvider, "_use_rest_transport", lambda *args: False)
    monkeypatch.setattr(GeminiProvider, "_generate_with_timeout_fn", lambda self, fn, timeout: fn())
    answer = {"text": "third", "sources": [{"title": "example", "url": "https://example.org"}]}
    def search(self, prompt, model, **kwargs):
        calls.append(model)
        return answer
    monkeypatch.setattr(OpenAIOfficialProvider, "generate_with_web_search", search)
    meta = {}
    assert run("chat", web_search=True, result_metadata=meta) == answer
    assert calls == [NEON, HYDROGEN, OPENAI]
    assert meta["model_used"] == OPENAI


def test_pinned_offline_recovery_is_one_attempt(three_routes):
    three_routes.error = LLMTimeoutError("timeout")
    with pytest.raises(LLMTimeoutError):
        run("chat", model=NEON, single_attempt=True)
    assert [m for m, _ in three_routes.calls] == [NEON]


def test_search_block_is_permanent(three_routes, monkeypatch):
    calls = []

    def blocked(**kwargs):
        calls.append(kwargs["model"])
        return SimpleNamespace(text=None, candidates=[], prompt_feedback=SimpleNamespace(block_reason="SAFETY"))

    client = SimpleNamespace(models=SimpleNamespace(generate_content=blocked))
    monkeypatch.setattr(GeminiProvider, "_get_client", lambda *args: client)
    monkeypatch.setattr(GeminiProvider, "_use_rest_transport", lambda *args: False)
    monkeypatch.setattr(GeminiProvider, "_generate_with_timeout_fn", lambda self, fn, timeout: fn())
    with pytest.raises(LLMConfigurationError):
        run("chat", web_search=True)
    assert calls == [NEON]


@pytest.mark.parametrize("task", ["analysis", "title", "metadata"])
def test_auxiliary_failover_works_for_direct_calls_and_service_providers(three_routes, task):
    from src.llm.factory import get_llm_provider_for_task

    state = three_routes
    state.error = state.hydrogen_error = TimeoutError("read timeout")
    state.use_full_budget = True
    for path in ("direct", "service"):
        state.calls.clear()
        meta = {}
        if path == "direct":
            assert run(task, result_metadata=meta) == "third"
        else:
            provider = get_llm_provider_for_task(task)
            assert provider.generate("test", timeout=80, total_timeout=170, result_metadata=meta) == "third"
        assert [m for m, _ in state.calls] == [HYDROGEN, NEON, OPENAI]
        assert sum(t for _, t in state.calls[:2]) <= 120
        assert meta["attempt"] == 3 and meta["real_model_used"] == OPENAI
    state.calls.clear()
    with pytest.raises(LLMTimeoutError):
        run(task, model=HYDROGEN)
    assert [m for m, _ in state.calls] == [HYDROGEN, HYDROGEN]
