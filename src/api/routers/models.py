"""
Model listing API endpoint.

Supports both legacy (MODEL_REGISTRY) and new (YAML config) systems.
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Dict, List, Optional

from src.llm.models import MODEL_REGISTRY
from src.api.utils.concurrency import run_blocking


router = APIRouter()


class ModelInfo(BaseModel):
    """Model information."""
    alias: str
    name: str
    description: str
    supports_thinking: bool
    priority: int
    available: bool
    real_model: Optional[str] = None


class ProviderInfo(BaseModel):
    """Provider information with grouped models."""
    id: str
    name: str
    description: str
    models: List[ModelInfo]


class ModelListResponse(BaseModel):
    """Response for model list endpoint (grouped by provider)."""
    providers: List[ProviderInfo]
    task_defaults: Dict[str, str] = Field(default_factory=dict)


class LegacyModelInfo(BaseModel):
    """Legacy model information (flat list)."""
    alias: str
    provider: str
    real_model: str
    description: str
    supports_thinking: bool


class LegacyModelListResponse(BaseModel):
    """Legacy response for model list endpoint (flat list)."""
    models: List[LegacyModelInfo]


def _provider_label(provider: ProviderInfo) -> str:
    """Short supplier label for display, e.g. "Gemini 官方 API" -> "Gemini 官方"."""
    name = provider.name.strip()
    return name[:-4].strip() if name.upper().endswith(" API") else name


def _label_shared_models(providers: List[ProviderInfo]) -> None:
    """Show only the model name; add the supplier only when one model is served by several suppliers.

    Users pick models by name. "GPT-6.2 Sol" is enough when only one supplier has it, but when the same
    real model (e.g. Gemini 3.8 Flash) is reachable through both the official API and a relay, the two
    entries must be distinguishable.
    """
    suppliers: Dict[str, set] = {}
    for provider in providers:
        for model in provider.models:
            suppliers.setdefault(model.real_model or model.alias, set()).add(provider.id)
    for provider in providers:
        for model in provider.models:
            if len(suppliers[model.real_model or model.alias]) > 1:
                model.name = f"{model.name}（{_provider_label(provider)}）"


@router.get("/models", response_model=ModelListResponse)
async def list_models():
    """List all available LLM models without blocking the request loop."""
    return await run_blocking(_list_models_sync)


def _list_models_sync() -> ModelListResponse:
    """
    List all available LLM models (grouped by provider).

    Returns a list of providers with their models, including availability status.
    Uses new YAML config system if available, falls back to legacy MODEL_REGISTRY.
    """
    # Try new config system first
    try:
        from src.llm.config_loader import get_config_loader
        import yaml

        config_loader = get_config_loader()
        config = config_loader.load()

        providers = []
        for provider_id, provider in config.providers.items():
            if not provider.enabled:
                continue

            models = []
            for model in provider.models:
                if not model.enabled or not model.visible:
                    continue

                # Check if there's at least one valid API key
                has_valid_key = any(k.enabled and k.key for k in provider.api_keys)

                models.append(
                    ModelInfo(
                        alias=model.alias,
                        name=model.name,
                        description=model.description,
                        supports_thinking=model.supports_thinking,
                        priority=model.priority,
                        available=has_valid_key,
                        real_model=model.real_model,
                    )
                )

            # Sort models by priority
            models.sort(key=lambda m: m.priority)

            providers.append(
                ProviderInfo(
                    id=provider_id,
                    name=provider.name,
                    description=provider.description,
                    models=models,
                )
            )

        # Sort providers by group_priority
        providers.sort(key=lambda p: config.providers[p.id].group_priority)
        _label_shared_models(providers)

        return ModelListResponse(
            providers=providers,
            task_defaults=dict(config.task_defaults),
        )

    except (FileNotFoundError, yaml.YAMLError, ValueError, KeyError) as e:
        # Expected errors - fall back to legacy system
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"[Models API] New config system failed, using legacy: {e}")

        # Group legacy models by provider
        provider_map = {}
        for alias, config in MODEL_REGISTRY.items():
            provider_name = config["provider"]
            if provider_name not in provider_map:
                provider_map[provider_name] = {
                    "id": provider_name,
                    "name": provider_name.capitalize(),
                    "description": f"{provider_name.capitalize()} models",
                    "models": [],
                }

            provider_map[provider_name]["models"].append(
                ModelInfo(
                    alias=alias,
                    name=alias,
                    description=config["description"],
                    supports_thinking=config.get("supports_thinking", False),
                    priority=1,
                    available=True,  # Assume available in legacy mode
                    real_model=config["real_model"],
                )
            )

        providers = [
            ProviderInfo(**provider_data)
            for provider_data in provider_map.values()
        ]

        return ModelListResponse(providers=providers)

    except Exception as e:
        # Unexpected errors - log and re-raise
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"[Models API] Unexpected error: {e}", exc_info=True)
        raise


@router.get("/models/legacy", response_model=LegacyModelListResponse)
async def list_models_legacy():
    """
    List all available LLM models (legacy flat list format).

    Kept for backward compatibility.
    """
    models = []
    for alias, config in MODEL_REGISTRY.items():
        models.append(
            LegacyModelInfo(
                alias=alias,
                provider=config["provider"],
                real_model=config["real_model"],
                description=config["description"],
                supports_thinking=config.get("supports_thinking", False),
            )
        )

    # Sort by provider, then by alias
    models.sort(key=lambda m: (m.provider, m.alias))

    return LegacyModelListResponse(models=models)
