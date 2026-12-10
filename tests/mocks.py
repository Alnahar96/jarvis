"""Mock HTTP transport and canned provider responses (no network)."""

from __future__ import annotations

import json
from typing import Any

from app.providers.base import ProviderError
from app.providers.http import HttpResponse

GEMINI_KEY = "AIza-test-key-000000000000"
OPENAI_KEY = "sk-test-openai-key-0000000000"


class MockTransport:
    """Returns scripted responses in order (the last one repeats); records every request."""

    def __init__(self, *responses: HttpResponse | Exception) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, method: str, url: str, headers: dict[str, str], data: bytes | None,
                       timeout: float) -> HttpResponse:
        self.calls.append({
            "method": method, "url": url, "headers": dict(headers),
            "body": json.loads(data.decode("utf-8")) if data else None, "timeout": timeout,
        })
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    def bodies(self) -> list[dict[str, Any]]:
        return [call["body"] for call in self.calls]


def gemini_call(name: str, args: dict[str, Any], *, signature: str = "sig-A", call_id: str | None = None,
                tokens: tuple[int, int, int] = (120, 12, 8)) -> HttpResponse:
    fc: dict[str, Any] = {"name": name, "args": args}
    if call_id:
        fc["id"] = call_id
    return HttpResponse(200, {
        "candidates": [{"content": {"role": "model", "parts": [{"functionCall": fc, "thoughtSignature": signature}]},
                        "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1],
                          "thoughtsTokenCount": tokens[2]},
        "modelVersion": "gemini-3.5-flash",
    })


def gemini_calls(*calls: tuple[str, dict[str, Any]]) -> HttpResponse:
    parts = []
    for index, (name, args) in enumerate(calls):
        part: dict[str, Any] = {"functionCall": {"name": name, "args": args}}
        if index == 0:
            part["thoughtSignature"] = "sig-parallel"
        parts.append(part)
    return HttpResponse(200, {"candidates": [{"content": {"role": "model", "parts": parts}}],
                              "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 5}})


def gemini_text(text: str, *, tokens: tuple[int, int] = (150, 20)) -> HttpResponse:
    return HttpResponse(200, {
        "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1]},
        "modelVersion": "gemini-3.5-flash",
    })


def openai_call(name: str, args: Any, *, call_id: str = "call_1", tokens: tuple[int, int] = (200, 30)) -> HttpResponse:
    arguments = args if isinstance(args, str) else json.dumps(args)
    return HttpResponse(200, {
        "model": "gpt-5.4-mini",
        "output": [
            {"type": "reasoning", "id": "rs_1", "encrypted_content": "enc-reasoning", "summary": []},
            {"type": "function_call", "id": "fc_1", "call_id": call_id, "name": name, "arguments": arguments},
        ],
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
    })


def openai_text(text: str, *, tokens: tuple[int, int] = (250, 40)) -> HttpResponse:
    return HttpResponse(200, {
        "model": "gpt-5.4-mini",
        "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
    })


def http_error(status: int, retry_after: str | None = None) -> HttpResponse:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    return HttpResponse(status, {"error": {"code": status, "message": "mock error"}}, headers)


NETWORK_DOWN = ProviderError("provider_unreachable", retryable=True)
