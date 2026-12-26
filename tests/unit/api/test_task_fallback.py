"""Task defaults can name a backup even when generic model fallback is disabled."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api.utils import llm_factory
from src.llm import provider_adapter
from src.llm.config_loader import ConfigLoader
from src.llm.errors import LLMUpstreamUnavailableError


@pytest.fixture
def routes(monkeypatch):
    calls, failing = [], set()
    for key in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(key, "test-only")
    loader = ConfigLoader(str(Path(__file__).resolve().parents[3] / "config/llm_providers.yaml"))
    monkeypatch.setattr(provider_adapter, "get_config_loader", lambda: loader)
    monkeypatch.setattr(provider_adapter, "bounded_sleep", lambda _: None)
    monkeypatch.setattr(llm_factory, "get_task_model_alias", lambda task: "gpt-6.2-sol")
    monkeypatch.setattr(llm_factory, "get_task_fallback_alias",
                        lambda task: "gemini-flash" if task == "post" else None)
    monkeypatch.setattr(llm_factory, "get_provider_adapter", provider_adapter.ProviderAdapter)

    def create_provider(self, attempt):
        def generate(**kwargs):
            alias = attempt.model.alias
            calls.append(alias)
            if alias in failing:
                raise LLMUpstreamUnavailableError(f"{alias} down")
            return f"from {alias}"
        return SimpleNamespace(generate=generate)

    monkeypatch.setattr(provider_adapter.ProviderAdapter, "create_provider", create_provider)
    return calls, failing


def test_default_model_failure_falls_back_to_task_fallback(routes):
    calls, failing = routes
    failing.add("gpt-6.2-sol")
    meta = {}
    assert llm_factory.generate_with_fallback("p", task_type="post", result_metadata=meta) == "from gemini-flash"
    assert calls == ["gpt-6.2-sol", "gemini-flash"]
    assert meta["model_used"] == "gemini-flash" and meta["fallback_used"] is True
    assert meta["attempt"] == 2


def test_default_model_success_skips_fallback(routes):
    calls, _ = routes
    assert llm_factory.generate_with_fallback("p", task_type="post", result_metadata={}) == "from gpt-6.2-sol"
    assert calls == ["gpt-6.2-sol"]


def test_explicit_model_never_uses_task_fallback(routes):
    calls, failing = routes
    failing.add("gpt-6.2-sol")
    with pytest.raises(LLMUpstreamUnavailableError):
        llm_factory.generate_with_fallback("p", task_type="post", model="gpt-6.2-sol", result_metadata={})
    assert calls == ["gpt-6.2-sol", "gpt-6.2-sol"]


def test_task_without_fallback_reraises(routes):
    calls, failing = routes
    failing.add("gpt-6.2-sol")
    with pytest.raises(LLMUpstreamUnavailableError):
        llm_factory.generate_with_fallback("p", task_type="slack", result_metadata={})
    assert calls == ["gpt-6.2-sol", "gpt-6.2-sol"]
