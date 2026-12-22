import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from app.config import GROQ_BASE_URL, Settings
from app.llm.client import (
    FakeLLMClient,
    LLMError,
    OpenAICompatibleClient,
    build_llm_client,
)

API_KEY = "gsk_test_secret_key"
MESSAGES = [{"role": "system", "content": "Reply in JSON."}, {"role": "user", "content": "Hi"}]

Handler = Callable[[httpx2.Request], Any]


def completion(content: str | None = '{"ok": true}', finish_reason: str = "stop") -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "openai/gpt-oss-120b",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
    }


def error_body(message: str, code: str = "error", **extra: Any) -> dict[str, Any]:
    return {"error": {"message": message, "type": "invalid_request_error", "code": code, **extra}}


class Recorder:
    """Mock transport that replays scripted responses and records requests."""

    def __init__(self, *responses: httpx2.Response | Exception | Handler) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if callable(response):
            result = response(request)
            if asyncio.iscoroutine(result):
                result = await result
            assert isinstance(result, httpx2.Response)
            return result
        return response

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


def make_client(recorder: Recorder, **overrides: Any) -> tuple[OpenAICompatibleClient, list[float]]:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    settings = Settings(_env_file=None, llm_api_key=API_KEY, **overrides)
    http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(recorder))
    return OpenAICompatibleClient(settings, http_client=http_client, sleep=fake_sleep), sleeps


def ok(content: str | None = '{"ok": true}', finish_reason: str = "stop") -> httpx2.Response:
    return httpx2.Response(200, json=completion(content, finish_reason))


async def test_request_goes_to_groq_with_json_mode() -> None:
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    assert await client.complete(MESSAGES) == '{"ok": true}'

    request = recorder.requests[0]
    assert str(request.url) == f"{GROQ_BASE_URL}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    body = recorder.bodies()[0]
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["temperature"] == 0.3
    assert body["max_completion_tokens"] == 4096
    assert "reasoning_effort" not in body
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"] == MESSAGES


async def test_reasoning_effort_is_forwarded_when_configured() -> None:
    recorder = Recorder(ok())
    client, _ = make_client(recorder, llm_reasoning_effort="low")

    await client.complete(MESSAGES)

    assert recorder.bodies()[0]["reasoning_effort"] == "low"


async def test_json_mode_can_be_disabled() -> None:
    recorder = Recorder(ok("plain"))
    client, _ = make_client(recorder)

    await client.complete(MESSAGES, json_mode=False)

    assert "response_format" not in recorder.bodies()[0]


async def test_rate_limit_honors_retry_after_then_succeeds() -> None:  # EC-LLM-02
    recorder = Recorder(
        httpx2.Response(429, json=error_body("Rate limit"), headers={"retry-after": "2"}),
        ok(),
    )
    client, sleeps = make_client(recorder)

    assert await client.complete(MESSAGES) == '{"ok": true}'
    assert sleeps == [2.0]


async def test_rate_limit_exhausts_retries_with_backoff() -> None:
    recorder = Recorder(*[httpx2.Response(429, json=error_body("Rate limit"))] * 3)
    client, sleeps = make_client(recorder)

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == "rate_limit"
    assert exc_info.value.status_code == 429
    assert len(recorder.requests) == 3
    assert sleeps == [0.5, 1.0]


async def test_long_retry_after_gives_up_immediately() -> None:  # EC-PERF-04
    recorder = Recorder(
        httpx2.Response(429, json=error_body("Rate limit"), headers={"retry-after": "60"})
    )
    client, sleeps = make_client(recorder)

    with pytest.raises(LLMError, match="429"):
        await client.complete(MESSAGES)

    assert len(recorder.requests) == 1 and sleeps == []


async def test_server_errors_are_retried() -> None:  # EC-LLM-03
    recorder = Recorder(
        httpx2.Response(503, json=error_body("Over capacity")),
        httpx2.Response(500, json=error_body("Oops")),
        ok(),
    )
    client, sleeps = make_client(recorder)

    assert await client.complete(MESSAGES) == '{"ok": true}'
    assert len(sleeps) == 2


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "auth"), (403, "auth"), (404, "not_found"), (400, "bad_request")],
)
async def test_client_errors_are_not_retried(status: int, kind: str) -> None:
    # EC-LLM-01, EC-LLM-06
    recorder = Recorder(httpx2.Response(status, json=error_body(f"Problem with {API_KEY}")))
    client, sleeps = make_client(recorder)

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == kind
    assert len(recorder.requests) == 1 and sleeps == []
    assert API_KEY not in str(exc_info.value)


async def test_json_mode_rejection_retries_once_without_it() -> None:  # EC-LLM-09
    recorder = Recorder(
        httpx2.Response(400, json=error_body("response_format `json_object` is not supported")),
        ok("plain text reply"),
    )
    client, _ = make_client(recorder)

    assert await client.complete(MESSAGES) == "plain text reply"
    bodies = recorder.bodies()
    assert "response_format" in bodies[0] and "response_format" not in bodies[1]


async def test_groq_json_validation_failure_is_invalid_response() -> None:
    body = error_body(
        "Failed to generate JSON",
        code="json_validate_failed",
        failed_generation='{"recommendations": [',
    )
    recorder = Recorder(httpx2.Response(400, json=body))
    client, _ = make_client(recorder)

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == "invalid_response"
    assert exc_info.value.raw_response == '{"recommendations": ['


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (ok('{"partial": ', finish_reason="length"), "truncated"),  # EC-LLM-08
        (ok("", finish_reason="content_filter"), "refused"),  # EC-LLM-07
        (ok(None), "empty"),  # EC-LLM-10
        (ok("   "), "empty"),
    ],
)
async def test_unusable_completions(response: httpx2.Response, kind: str) -> None:
    client, _ = make_client(Recorder(response))

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == kind


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx2.ReadTimeout("timed out"), "timeout"),  # EC-LLM-04
        (httpx2.ConnectError("connection refused"), "connection"),  # EC-LLM-05, EC-LLM-12
    ],
)
async def test_network_failures_are_retried_then_raised(error: Exception, kind: str) -> None:
    recorder = Recorder(error, error, error)
    client, sleeps = make_client(recorder)

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == kind
    assert len(recorder.requests) == 3 and len(sleeps) == 2


async def test_total_time_is_bounded() -> None:  # EC-PERF-04
    async def slow(_request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(5)
        return ok()

    client, _ = make_client(Recorder(slow), llm_total_timeout_seconds=0.05)

    with pytest.raises(LLMError) as exc_info:
        await client.complete(MESSAGES)

    assert exc_info.value.kind == "timeout"


def test_client_requires_a_key_for_groq() -> None:
    settings = Settings(_env_file=None)

    with pytest.raises(LLMError) as exc_info:
        OpenAICompatibleClient(settings)

    assert exc_info.value.kind == "not_configured"
    assert build_llm_client(settings) is None  # EC-FB-04
    assert isinstance(
        build_llm_client(Settings(_env_file=None, llm_api_key=API_KEY)), OpenAICompatibleClient
    )


async def test_fake_client_replays_script_and_records_calls() -> None:
    fake = FakeLLMClient(["first", LLMError("boom", kind="server")])

    assert await fake.complete(MESSAGES) == "first"
    with pytest.raises(LLMError, match="boom"):
        await fake.complete(MESSAGES)
    with pytest.raises(LLMError, match="no scripted responses"):
        await fake.complete(MESSAGES)
    assert len(fake.calls) == 3
