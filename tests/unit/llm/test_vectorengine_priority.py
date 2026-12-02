"""Guard the deployed relay-first, official-fallback routing policy."""
from pathlib import Path

import pytest

from src.llm.config_loader import ConfigLoader
from src.llm.config_models import is_relay_provider
from src.llm.fallback_strategy import FallbackStrategy
from src.llm.provider_adapter import ProviderAdapter

ROOT = Path(__file__).resolve().parents[3]


def load_config(monkeypatch):
    monkeypatch.setenv("VECTORENGINE_API_KEY", "test-relay-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-official-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    return ConfigLoader(str(ROOT / "config/llm_providers.yaml")).load()


def task_route(monkeypatch, task):
    """Real models the adapter would try for a task default, after the four-attempt cap."""
    config = load_config(monkeypatch)
    adapter = ProviderAdapter.__new__(ProviderAdapter)
    adapter.model_alias = config.task_defaults[task]
    adapter.attempt_plan = FallbackStrategy(config).build_attempt_plan(adapter.model_alias)
    return [(a.provider.provider_id, a.model.real_model) for a in adapter._bounded_attempt_plan()]


@pytest.mark.parametrize("task,model", [
    ("longform", "gemini-4-hydrogen"), ("analysis", "gemini-4-hydrogen"),
    ("metadata", "gemini-4-hydrogen"), ("post", "gemini-4-neon"),
    ("post_optimize", "gemini-4-neon"), ("title", "gemini-4-hydrogen"),
    ("slack", "gemini-4-neon"), ("chat", "gemini-4-neon"),
])
def test_default_tasks_use_only_selected_official_model(monkeypatch, task, model):
    route = task_route(monkeypatch, task)
    assert route and set(route) == {("gemini-official", model)}


def test_models_marked_no_fallback_are_never_fallback_targets(monkeypatch):
    config = load_config(monkeypatch)
    excluded = {m.alias for p in config.providers.values() for m in p.models if not m.fallback}
    assert {"gemini-official-argon", "qwen-plus"} <= excluded
    strategy = FallbackStrategy(config)
    for provider in config.providers.values():
        for model in provider.models:
            later = {a.model.alias for a in strategy.build_attempt_plan(model.alias)[1:]} - {model.alias}
            assert not later & excluded, model.alias
