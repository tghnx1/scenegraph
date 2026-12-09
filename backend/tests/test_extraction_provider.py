"""Exercise shared selection and requests through the actual OpenAI SDK."""

import json

import httpx
import pytest

from app.artist_tag_extraction import TagExtractionConfig, create_chat_completion, create_extraction_client
from app.event_tag_extraction import EventTagExtractionConfig
from app.extraction_provider import provider_name
from app.promoter_role_backfill import extraction_config_hash


@pytest.fixture
def extraction_env(monkeypatch):
    for name in ("LLM_API_KEY", "LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "OPENROUTER_EXTRACTION_MODEL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "EXTRACTION_PROVIDER": "kimi_code", "KIMI_EXTRACTION_MODEL": "old-model",
        "EVENT_TAG_EXTRACTION_MAX_TEXT_CHARS": "7000", "EVENT_TAG_EXTRACTION_MAX_TAGS": "12",
        "EVENT_TAG_EXTRACTION_CHUNK_CHARS": "800", "ARTIST_TAG_EXTRACTION_MAX_BIO_CHARS": "6000",
        "ARTIST_TAG_EXTRACTION_MAX_TAGS": "32", "ARTIST_TAG_EXTRACTION_CHUNK_CHARS": "600",
    }.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_generic_openrouter_key_overrides_pinned_legacy_provider(extraction_env):
    # Given a deployed config still pointing at Kimi.
    extraction_env.setenv("LLM_API_KEY", "sk-or-v1-test")
    # When both extraction paths load their configuration.
    event = EventTagExtractionConfig.from_env()
    artist = TagExtractionConfig.from_env()
    # Then they agree on the new provider and default model.
    assert (event.provider, event.model) == (artist.provider, artist.model)
    assert event.provider == "openrouter"
    assert event.model == "deepseek/deepseek-v4.1-flash"
    assert artist.base_url == "https://openrouter.ai/api/v1"


def test_openrouter_custom_model_reaches_sdk_request(extraction_env):
    # Given one key and an optional model override.
    extraction_env.setenv("LLM_API_KEY", "sk-or-v1-test")
    extraction_env.setenv("LLM_MODEL", "test/custom-model")
    config = TagExtractionConfig.from_env()
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 0, "model": config.model,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": '{"tags":[]}'}}],
        })

    # When a real SDK client serializes and sends a completion.
    with create_extraction_client(config) as original:
        with original.with_options(http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
            result = create_chat_completion(client, prompt="example", config=config, max_tokens=8192)
    # Then authentication, route, model and structured output use OpenRouter conventions.
    assert result == '{"tags":[]}'
    assert str(requests[0].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer sk-or-v1-test"
    body = json.loads(requests[0].content)
    assert body["model"] == "test/custom-model"
    assert body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == 8192
    assert "reasoning_effort" not in body


def test_key_rotation_keeps_hash_but_model_switch_changes_it(extraction_env):
    # Given an OpenRouter configuration.
    extraction_env.setenv("LLM_API_KEY", "sk-or-v1-first")
    config = EventTagExtractionConfig.from_env()
    original = extraction_config_hash(config)
    # When credentials rotate.
    extraction_env.setenv("LLM_API_KEY", "sk-or-v1-second")
    assert extraction_config_hash(EventTagExtractionConfig.from_env()) == original
    # When the model changes, persisted provenance must differ.
    extraction_env.setenv("LLM_MODEL", "another/model")
    assert extraction_config_hash(EventTagExtractionConfig.from_env()) != original


def test_unknown_generic_key_requires_provider(extraction_env):
    # Given a key whose vendor cannot be determined reliably.
    extraction_env.setenv("LLM_API_KEY", "sk-test-unknown")
    # When selection occurs, then it fails before making a request.
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        provider_name()


def test_legacy_kimi_configuration_keeps_working(extraction_env):
    # Given no generic key, when settings load, then the legacy provider survives.
    assert EventTagExtractionConfig.from_env().model == "old-model"
    assert TagExtractionConfig.from_env().provider == "kimi_code"
