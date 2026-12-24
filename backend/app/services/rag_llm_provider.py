"""Provider-independent LLM access for RAG answer generation.

No LLM integration existed in this repository to reuse. Gemini is implemented
with plain HTTP (httpx is already a dependency) so the provider stays
replaceable and needs no vendor SDK. Keys come from the environment and are
never logged or returned to the frontend.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

DEFAULT_MODEL = "gemini-2.0-flash"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_MAX_OUTPUT_TOKENS = 1024
DEFAULT_TEMPERATURE = 0.1
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class LlmError(RuntimeError):
    """Base LLM failure."""


class LlmUnavailableError(LlmError):
    """Provider is disabled or not configured."""


class LlmAuthError(LlmError):
    """Invalid or missing credentials - never retried."""


class LlmRateLimitError(LlmError):
    """Transient rate limit - retryable."""


class LlmTimeoutError(LlmError):
    """Request timeout - retryable."""


class LlmTransientError(LlmError):
    """Upstream 5xx/network failure - retryable."""


class LlmRequestError(LlmError):
    """Malformed request or unusable response - never retried."""


@dataclass(frozen=True)
class LlmResponse:
    text: str
    provider: str
    model: str
    usage: dict | None = None
    finish_reason: str | None = None


class LlmProvider:
    name = "base"
    is_external = True

    def available(self) -> bool:
        return False

    def generate(self, *, system: str, prompt: str, max_output_tokens: int,
                 temperature: float, timeout: float) -> LlmResponse:
        raise LlmUnavailableError("No LLM provider is configured")


class UnavailableLlmProvider(LlmProvider):
    name = "unavailable"
    is_external = False

    def __init__(self, reason: str):
        self.reason = reason

    def generate(self, **kwargs) -> LlmResponse:
        raise LlmUnavailableError(self.reason)


@dataclass(frozen=True)
class LlmConfig:
    enabled: bool
    provider: str
    model: str
    timeout: float
    max_retries: int
    max_output_tokens: int
    temperature: float
    api_key_configured: bool

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "model": self.model,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "max_output_tokens": self.max_output_tokens,
            "temperature": self.temperature,
            "api_key_configured": self.api_key_configured,
        }


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def llm_config() -> LlmConfig:
    api_key = os.getenv("RAG_LLM_API_KEY") or os.getenv("GEMINI_API_KEY")
    return LlmConfig(
        enabled=_env_bool("RAG_LLM_ENABLED", False),
        provider=os.getenv("RAG_LLM_PROVIDER", "gemini").strip().lower(),
        model=os.getenv("RAG_LLM_MODEL", DEFAULT_MODEL),
        timeout=float(os.getenv("RAG_LLM_TIMEOUT", str(DEFAULT_TIMEOUT))),
        max_retries=max(0, int(os.getenv("RAG_LLM_MAX_RETRIES", str(DEFAULT_MAX_RETRIES)))),
        max_output_tokens=max(
            1, int(os.getenv("RAG_LLM_MAX_OUTPUT_TOKENS", str(DEFAULT_MAX_OUTPUT_TOKENS)))
        ),
        temperature=float(os.getenv("RAG_LLM_TEMPERATURE", str(DEFAULT_TEMPERATURE))),
        api_key_configured=bool(api_key),
    )


class GeminiLlmProvider(LlmProvider):
    name = "gemini"
    is_external = True

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None, client: httpx.Client | None = None,
                 timeout: float | None = None):
        self.api_key = (
            api_key if api_key is not None
            else (os.getenv("RAG_LLM_API_KEY") or os.getenv("GEMINI_API_KEY"))
        )
        self.model = model or os.getenv("RAG_LLM_MODEL", DEFAULT_MODEL)
        self.base_url = (base_url or os.getenv("RAG_LLM_BASE_URL")
                         or GEMINI_BASE_URL).rstrip("/")
        self.timeout = timeout or float(
            os.getenv("RAG_LLM_TIMEOUT", str(DEFAULT_TIMEOUT))
        )
        self._client = client

    def available(self) -> bool:
        return bool(self.api_key)

    def _post(self, url: str, **kwargs):
        if self._client is not None:
            return self._client.post(url, **kwargs)
        with httpx.Client() as client:
            return client.post(url, **kwargs)

    def generate(self, *, system: str, prompt: str, max_output_tokens: int,
                 temperature: float, timeout: float) -> LlmResponse:
        if not self.api_key:
            raise LlmUnavailableError(
                "RAG_LLM_API_KEY (or GEMINI_API_KEY) is not configured"
            )
        url = f"{self.base_url}/models/{self.model}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_output_tokens,
                "responseMimeType": "application/json",
            },
        }
        try:
            response = self._post(
                url,
                json=payload,
                headers={
                    "x-goog-api-key": self.api_key,
                    "content-type": "application/json",
                },
                timeout=timeout or self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise LlmTimeoutError("LLM request timed out") from exc
        except httpx.RequestError as exc:
            raise LlmTransientError(
                f"LLM network failure: {type(exc).__name__}"
            ) from exc

        if response.status_code in (401, 403):
            raise LlmAuthError("LLM credentials were rejected")
        if response.status_code == 429:
            raise LlmRateLimitError("LLM rate limit exceeded")
        if response.status_code >= 500:
            raise LlmTransientError(
                f"LLM upstream error {response.status_code}"
            )
        if response.status_code >= 400:
            raise LlmRequestError(
                f"LLM request rejected with status {response.status_code}"
            )
        try:
            data = response.json()
            candidate = (data.get("candidates") or [{}])[0]
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "".join(part.get("text") or "" for part in parts).strip()
        except Exception as exc:
            raise LlmRequestError("LLM returned an unreadable response") from exc
        if not text:
            raise LlmRequestError("LLM returned an empty response")
        return LlmResponse(
            text=text,
            provider=self.name,
            model=self.model,
            usage=data.get("usageMetadata"),
            finish_reason=candidate.get("finishReason"),
        )


def get_llm_provider() -> LlmProvider:
    config = llm_config()
    if not config.enabled:
        return UnavailableLlmProvider(
            "RAG LLM generation is disabled (RAG_LLM_ENABLED)"
        )
    if config.provider != "gemini":
        return UnavailableLlmProvider(
            f"Unsupported RAG_LLM_PROVIDER {config.provider!r}; supported: gemini"
        )
    provider = GeminiLlmProvider(model=config.model, timeout=config.timeout)
    if not provider.available():
        return UnavailableLlmProvider(
            "RAG_LLM_API_KEY (or GEMINI_API_KEY) is not configured"
        )
    return provider
