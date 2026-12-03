"""Resolve the shared extraction provider; generic credentials override legacy settings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlparse

from openai import AzureOpenAI, OpenAI


@dataclass(frozen=True, slots=True)
class ProviderDefaults:
    prefix: str
    endpoint: str
    model: str


PROVIDERS: Final = {
    "azure": ProviderDefaults("AZURE_OPENAI", "", ""),
    "moonshot": ProviderDefaults("MOONSHOT", "https://api.moonshot.ai/v1", ""),
    "kimi_code": ProviderDefaults("KIMI", "https://api.kimi.ai/coding/v1", ""),
    "openrouter": ProviderDefaults("OPENROUTER", "https://openrouter.ai/api/v1", "deepseek/deepseek-v4.1-flash"),
}


def provider_name() -> str:
    """Recognize OpenRouter keys; keep explicit selection for other key formats."""
    key = os.environ.get("LLM_API_KEY", "").strip()
    provider = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if key and not provider:
        if key.startswith("sk-or-"):
            provider = "openrouter"
        else:
            raise ValueError("Set LLM_PROVIDER for a key without a recognizable provider prefix")
    provider = provider or os.environ.get("EXTRACTION_PROVIDER", "azure").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError("Extraction provider must be azure, moonshot, kimi_code, or openrouter")
    return provider


def provider_key_name(provider: str) -> str:
    """Use the generic key when configured, otherwise the provider-specific key."""
    if os.environ.get("LLM_API_KEY", "").strip():
        return "LLM_API_KEY"
    return f"{PROVIDERS[provider].prefix}_API_KEY"


def provider_model(provider: str) -> str:
    defaults = PROVIDERS[provider]
    legacy_name = (
        "AZURE_OPENAI_EXTRACTION_DEPLOYMENT" if provider == "azure"
        else f"{defaults.prefix}_EXTRACTION_MODEL"
    )
    model = (os.environ.get("LLM_MODEL", "").strip()
             or os.environ.get(legacy_name, "").strip() or defaults.model)
    if not model:
        raise ValueError(f"{legacy_name} must be set")
    return model


def provider_endpoint(provider: str) -> str:
    defaults = PROVIDERS[provider]
    legacy_name = "AZURE_OPENAI_ENDPOINT" if provider == "azure" else f"{defaults.prefix}_BASE_URL"
    endpoint = (os.environ.get("LLM_BASE_URL", "").strip()
                or os.environ.get(legacy_name, "").strip() or defaults.endpoint)
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{legacy_name} must be an absolute HTTP(S) URL")
    return endpoint


def provider_reasoning_effort(provider: str) -> str:
    return os.environ.get(f"{PROVIDERS[provider].prefix}_REASONING_EFFORT", "low").strip() or "low"


def provider_client(provider: str, endpoint: str = "") -> OpenAI | AzureOpenAI:
    """Build the SDK client without putting credentials in config hashes or errors."""
    key_name = provider_key_name(provider)
    key = os.environ.get(key_name, "").strip()
    if not key:
        raise RuntimeError(f"{key_name} must be set for {provider} tag extraction")
    if provider == "azure":
        api_version = os.environ.get("AZURE_OPENAI_CHAT_API_VERSION", "").strip()
        if not api_version:
            raise ValueError("AZURE_OPENAI_CHAT_API_VERSION must be set")
        return AzureOpenAI(api_key=key, azure_endpoint=endpoint or provider_endpoint(provider), api_version=api_version)
    return OpenAI(api_key=key, base_url=endpoint or provider_endpoint(provider))
