"""长文审校的阶段预算（2026-12-15）：每次尝试 180 秒、含重试整体 360 秒，不被模型默认的 120 秒吃掉重试。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.model_config import ModelConfig
from src.llm.phase_provider import phase_provider
from src.llm.provider_adapter import LLMUpstreamUnavailableError, ProviderAdapter

ROOT = Path(__file__).resolve().parents[3]


def test_review_phase_budget_applies_to_every_model_choice():
    config = ModelConfig(str(ROOT / "config" / "translation_models.yaml"))
    choices = [{}] + [{"model_override": m} for m in config.get_available_models()] + [
        {"profile": p} for p in config.get_available_profiles()]
    for kwargs in choices:
        review = config.get_model_for_phase("phase2_refine", **kwargs)
        assert (review["timeout"], review["total_timeout"]) == (180, 360), kwargs
        assert "total_timeout" not in config.get_model_for_phase("phase1_draft", **kwargs)
    assert "phase_budgets" not in config.get_available_profiles()
    # 返回的是副本：叠加预算不改到共享配置
    assert "timeout" not in config.config["default"]["phase2_refine"]


def test_phase_budget_rejects_total_shorter_than_attempt():
    provider = SimpleNamespace(generate=lambda *a, **k: "x")
    with pytest.raises(ValueError):
        phase_provider(provider, {"timeout": 180, "total_timeout": 60})


class _Transport:
    """第一次尝试超时，第二次成功；记下每次拿到的超时。"""

    def __init__(self):
        self.timeouts = []

    def generate(self, prompt, timeout=None, **kwargs):
        self.timeouts.append(timeout)
        if len(self.timeouts) == 1:
            raise LLMUpstreamUnavailableError("504 DEADLINE_EXCEEDED")
        return "ok"


def _adapter(transport):
    adapter = object.__new__(ProviderAdapter)
    plan = SimpleNamespace(
        provider=SimpleNamespace(provider_id="gemini-official", type="gemini", rate_limit=None, base_url=None),
        model=SimpleNamespace(alias="gemini-4-neon", real_model="gemini-4-neon", config={"timeout": 120}),
        api_key=SimpleNamespace(name="k", key="k"),
    )
    adapter.model_alias = "gemini-4-neon"
    adapter.attempt_plan = [plan]
    adapter._provider_cache = {}
    adapter.create_provider = lambda attempt: transport
    return adapter


def test_review_phase_retry_gets_its_own_attempt_budget(monkeypatch):
    transport = _Transport()
    adapter = _adapter(transport)
    monkeypatch.setattr("src.llm.provider_adapter.is_relay_provider", lambda provider: False)
    routed = adapter.as_llm_provider()
    review = phase_provider(routed, {"temperature": 0.3, "timeout": 180, "total_timeout": 360})
    assert review.generate("prompt") == "ok"
    # 每次尝试都按阶段的 180 秒，而不是模型默认的 120 秒；第二次不是只剩十几秒
    assert len(transport.timeouts) == 2
    assert all(170 < t <= 180 for t in transport.timeouts), transport.timeouts


def test_phases_without_budget_keep_the_model_default(monkeypatch):
    transport = _Transport()
    adapter = _adapter(transport)
    monkeypatch.setattr("src.llm.provider_adapter.is_relay_provider", lambda provider: False)
    draft = phase_provider(adapter.as_llm_provider(), {"temperature": 0.3})
    assert draft.generate("prompt") == "ok"
    assert all(t <= 120 for t in transport.timeouts), transport.timeouts
