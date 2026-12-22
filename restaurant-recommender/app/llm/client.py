"""LLM client interface, the OpenAI-compatible implementation used for Groq, and a test fake."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal, Protocol

import httpx2
import openai
from openai import AsyncOpenAI

from app.config import Settings

logger = logging.getLogger(__name__)

ChatMessage = dict[str, str]
Sleep = Callable[[float], Awaitable[None]]

LLMErrorKind = Literal[
    "not_configured",
    "auth",
    "not_found",
    "bad_request",
    "rate_limit",
    "server",
    "timeout",
    "connection",
    "empty",
    "truncated",
    "refused",
    "invalid_response",
    "ungrounded",
]

_INITIAL_BACKOFF_SECONDS = 0.5
# A longer server-requested wait would blow the request's latency budget, so fall back instead.
_MAX_RETRY_DELAY_SECONDS = 10.0


class LLMError(RuntimeError):
    """Single error type for every LLM failure; the orchestrator falls back on any of them."""

    def __init__(
        self,
        message: str,
        *,
        kind: LLMErrorKind,
        status_code: int | None = None,
        raw_response: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code
        self.raw_response = raw_response


class LLMClient(Protocol):
    model: str

    async def complete(self, messages: Sequence[ChatMessage], *, json_mode: bool = True) -> str:
        """Return the assistant's text reply, or raise ``LLMError``."""
        ...


def _retry_after_seconds(headers: httpx2.Headers | None) -> float | None:
    if headers is None:
        return None
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        value = headers.get(name)
        if value is None:
            continue
        try:
            seconds = float(value) * scale
        except ValueError:
            continue
        if seconds >= 0:
            return seconds
    return None


def _error_text(exc: openai.APIStatusError) -> str:
    body = exc.body
    if isinstance(body, dict):
        error = body.get("error", body)
        if isinstance(error, dict):
            parts = [str(error.get(key, "")) for key in ("code", "type", "message")]
            return " ".join(part for part in parts if part)
    return str(exc.message)


class OpenAICompatibleClient:
    """Chat-completions client for Groq (or any other OpenAI-compatible endpoint)."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx2.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if not settings.llm_enabled:
            raise LLMError(
                f"No API key configured for LLM provider '{settings.llm_provider}'",
                kind="not_configured",
            )
        self.model = settings.llm_model
        self._settings = settings
        self._sleep = sleep
        self._secret = settings.llm_api_key.get_secret_value() if settings.llm_api_key else ""
        self._client = AsyncOpenAI(
            api_key=self._secret or "not-needed",
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
            http_client=http_client,
        )

    async def complete(self, messages: Sequence[ChatMessage], *, json_mode: bool = True) -> str:
        try:
            async with asyncio.timeout(self._settings.llm_total_timeout_seconds):
                return await self._complete_with_retries(messages, json_mode)
        except TimeoutError as exc:
            raise LLMError(
                f"LLM did not respond within {self._settings.llm_total_timeout_seconds:g}s",
                kind="timeout",
            ) from exc

    async def _complete_with_retries(self, messages: Sequence[ChatMessage], json_mode: bool) -> str:
        retries_left = self._settings.llm_max_retries
        attempt = 0
        json_mode_fallback_used = False

        while True:
            try:
                return await self._complete_once(messages, json_mode)
            except _JSONModeUnsupportedError:
                if json_mode_fallback_used:
                    raise LLMError(
                        "Model rejected the request format", kind="bad_request"
                    ) from None
                logger.info("Model %s rejected JSON mode; retrying without it", self.model)
                json_mode, json_mode_fallback_used = False, True
            except _RetryableError as exc:
                if retries_left <= 0:
                    raise exc.error from None
                delay = exc.retry_after
                if delay is None:
                    delay = _INITIAL_BACKOFF_SECONDS * (2**attempt)
                if delay > _MAX_RETRY_DELAY_SECONDS:
                    raise exc.error from None
                logger.warning(
                    "LLM %s error (status %s); retrying in %.1fs",
                    exc.error.kind,
                    exc.error.status_code,
                    delay,
                )
                await self._sleep(delay)
                retries_left -= 1
                attempt += 1

    async def _complete_once(self, messages: Sequence[ChatMessage], json_mode: bool) -> str:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "temperature": self._settings.llm_temperature,
            "max_completion_tokens": self._settings.llm_max_tokens,
        }
        if self._settings.llm_reasoning_effort is not None:
            kwargs["reasoning_effort"] = self._settings.llm_reasoning_effort
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            response = await self._client.chat.completions.create(**kwargs)
        except openai.APIStatusError as exc:
            raise self._map_status_error(exc, json_mode) from None
        except openai.APITimeoutError:
            raise _RetryableError(LLMError("LLM request timed out", kind="timeout")) from None
        except openai.APIConnectionError:
            raise _RetryableError(
                LLMError("Could not connect to the LLM provider", kind="connection")
            ) from None

        if not response.choices:
            raise LLMError("LLM returned no choices", kind="empty")
        choice = response.choices[0]
        content = (choice.message.content or "").strip()
        if choice.finish_reason == "length":
            raise LLMError(
                "LLM response was cut off by the token limit",
                kind="truncated",
                raw_response=content or None,
            )
        if choice.finish_reason == "content_filter":
            raise LLMError("LLM provider refused the request", kind="refused")
        if not content:
            raise LLMError("LLM returned an empty response", kind="empty")
        return content

    def _map_status_error(self, exc: openai.APIStatusError, json_mode: bool) -> Exception:
        status = exc.status_code
        detail = self._redact(_error_text(exc))
        message = f"LLM provider returned HTTP {status}: {detail}"

        if status == 400 and "json_validate_failed" in detail:
            # Groq's JSON mode rejects replies that are not valid JSON; the caller can repair.
            body = exc.body if isinstance(exc.body, dict) else {}
            error = body.get("error", body)
            raw = error.get("failed_generation") if isinstance(error, dict) else None
            return LLMError(
                message,
                kind="invalid_response",
                status_code=status,
                raw_response=self._redact(raw) if isinstance(raw, str) else None,
            )
        if status == 400 and json_mode and "response_format" in detail:
            return _JSONModeUnsupportedError()
        if status in (401, 403):
            return LLMError(message, kind="auth", status_code=status)
        if status == 404:
            return LLMError(message, kind="not_found", status_code=status)
        if status == 429:
            return _RetryableError(
                LLMError(message, kind="rate_limit", status_code=status),
                retry_after=_retry_after_seconds(exc.response.headers),
            )
        if status == 408 or status >= 500:
            return _RetryableError(
                LLMError(message, kind="server", status_code=status),
                retry_after=_retry_after_seconds(exc.response.headers),
            )
        return LLMError(message, kind="bad_request", status_code=status)

    def _redact(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text

    async def aclose(self) -> None:
        await self._client.close()


class _RetryableError(Exception):
    def __init__(self, error: LLMError, retry_after: float | None = None) -> None:
        super().__init__(str(error))
        self.error = error
        self.retry_after = retry_after


class _JSONModeUnsupportedError(Exception):
    pass


class FakeLLMClient:
    """Scripted client for tests: returns or raises each queued item in order."""

    def __init__(self, responses: Sequence[str | Exception], model: str = "fake-model") -> None:
        self.model = model
        self._responses = list(responses)
        self.calls: list[list[ChatMessage]] = []

    async def complete(self, messages: Sequence[ChatMessage], *, json_mode: bool = True) -> str:
        self.calls.append([dict(message) for message in messages])
        if not self._responses:
            raise LLMError("FakeLLMClient has no scripted responses left", kind="empty")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def build_llm_client(settings: Settings) -> LLMClient | None:
    """Return the configured client, or ``None`` when no key is set (fallback-only mode)."""
    if not settings.llm_enabled:
        logger.warning(
            "LLM_API_KEY is not set for provider '%s'; using deterministic fallback only",
            settings.llm_provider,
        )
        return None
    return OpenAICompatibleClient(settings)
