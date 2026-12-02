"""
LLM 配置数据模型

定义了 LLM 配置文件的数据结构，包括：
- APIKeyConfig: API Key 配置
- ModelConfig: 模型配置
- RetryConfig: 重试配置
- ProviderConfig: Provider 配置
- FallbackMapping: 故障转移映射
- LLMConfig: 完整的 LLM 配置
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class APIKeyConfig:
    """API Key 配置"""
    key: str
    priority: int
    name: str
    enabled: bool = True


@dataclass
class ModelConfig:
    """模型配置"""
    alias: str
    real_model: str
    name: str
    description: str
    priority: int
    supports_thinking: bool
    config: Dict[str, Any]
    enabled: bool = True
    visible: bool = True  # 是否在模型选择列表中展示
    fallback: bool = True  # False：只在被直接指定时使用，不作为其他模型的兜底


@dataclass
class RetryConfig:
    """重试配置"""
    max_retries: int
    base_delay: float
    max_delay: float
    exponential_backoff: bool


@dataclass
class ProviderNetworkConfig:
    """Provider 网络配置"""
    proxy_mode: str
    http_proxy: Optional[str] = None
    https_proxy: Optional[str] = None
    no_proxy: Optional[str] = None


@dataclass(frozen=True)
class RateLimitConfig:
    """Provider-local quotas shared by model aliases in one server process."""
    max_concurrent: int
    requests_per_minute: int

    def __post_init__(self):
        for name in ("max_concurrent", "requests_per_minute"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"rate_limit.{name} must be a positive integer")


@dataclass
class ProviderConfig:
    """Provider 配置"""
    provider_id: str
    type: str
    name: str
    description: str
    api_keys: List[APIKeyConfig]
    models: List[ModelConfig]
    retry_config: RetryConfig
    network: Optional[ProviderNetworkConfig] = None
    rate_limit: Optional[RateLimitConfig] = None
    group_priority: int = 999  # 组优先级，数字越小越优先
    base_url: Optional[str] = None
    enabled: bool = True
    allow_cross_provider_fallback: bool = True
    relay: Optional[bool] = None  # 第三方中转为 True；未配置时只有 gemini 类型算官方


def is_relay_provider(provider: Any) -> bool:
    """中转失败要降级到官方；YAML 可显式声明，旧配置沿用「非 gemini 即中转」。"""
    relay = getattr(provider, "relay", None)
    return relay if relay is not None else getattr(provider, "type", "") != "gemini"


@dataclass
class FallbackMapping:
    """故障转移映射"""
    from_models: List[str]
    to_models: List[str]
    condition: str


@dataclass
class FallbackRules:
    """故障转移规则"""
    within_provider: Dict[str, Any]
    cross_provider: Dict[str, Any]


@dataclass
class LLMConfig:
    """完整的 LLM 配置"""
    providers: Dict[str, ProviderConfig]
    fallback_rules: Dict[str, Any]
    task_defaults: Dict[str, str]
    # 任务用默认模型且整条故障转移都失败时，再整体重试一次的模型（用户显式选模型时不用）
    task_fallbacks: Dict[str, str] = field(default_factory=dict)
