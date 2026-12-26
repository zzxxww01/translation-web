"""Exercise the production task defaults and real adapter, without network calls."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai.errors import ClientError, ServerError

from src.api.utils import llm_factory
from src.llm import execution_context, provider_adapter
from src.llm.config_loader import ConfigLoader
from src.llm.gemini import GeminiProvider
from src.llm.errors import (
    LLMConfigurationError,
    LLMDeadlineExceededError,
    LLMRequestCancelledError,
    LLMTimeoutError,
    LLMUpstreamUnavailableError,
)

NEON = "gemini-4-neon"
HYDROGEN = "gemini-4-hydrogen"


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.delenv("GEMINI_BACKUP_API_KEY", raising=False)
    loader = ConfigLoader(str(Path(__file__).resolve().parents[3] / "config/llm_providers.yaml"))
    monkeypatch.setattr("src.llm.config_loader.get_config_loader", lambda: loader)
    monkeypatch.setattr(provider_adapter, "get_config_loader", lambda: loader)
    provider_adapter.get_provider_adapter.cache_clear()
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(execution_context, "time", SimpleNamespace(
        monotonic=lambda: clock.now, sleep=lambda s: setattr(clock, "now", clock.now + s)))
    state = SimpleNamespace(calls=[], error=None, elapsed=0.0, fail_backup=False)

    def generate_once(self, *, attempt, timeout, **kwargs):
        model = attempt.model_name
        state.calls.append((model, timeout))
        if model == NEON and state.error:
            clock.now += state.elapsed
            raise state.error
        if state.fail_backup:
            raise LLMUpstreamUnavailableError("backup unavailable")
        return "ok"

    monkeypatch.setattr(GeminiProvider, "_generate_once", generate_once)
    yield state
    provider_adapter.get_provider_adapter.cache_clear()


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


def test_backup_failure_stops_after_two_attempts(transport):
    transport.error, transport.fail_backup = LLMTimeoutError("timeout"), True
    with pytest.raises(LLMUpstreamUnavailableError, match="backup unavailable"):
        run()
    assert [m for m, _ in transport.calls] == [NEON, HYDROGEN]
