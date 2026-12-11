"""Optional local AI provider: Ollama (0.4). Free, runs on this computer, nothing leaves the machine.

Documented API this adapter relies on (docs.ollama.com/api/chat, checked 2026-12-10):
- POST {base}/api/chat with {"model", "messages", "tools", "stream": false}; default base http://localhost:11434.
- tools: [{"type": "function", "function": {"name", "description", "parameters"}}].
- Tool calls arrive in message.tool_calls[].function {name, arguments (JSON object)}; content may be empty.
- Results go back as messages {"role": "tool", "content": "..."} after the assistant message with tool_calls.
- Token counts: prompt_eval_count (input) and eval_count (output). GET {base}/api/tags lists local models.

Small local models (3-8B parameters) follow tool schemas less reliably than Gemini; every proposal still passes
the same policy, scopes and approvals. On a low-end laptop expect slow answers: the run pauses at the request
deadline and can be continued.
"""

from __future__ import annotations

import ipaddress
import json
import urllib.parse
from typing import Any

from .base import ProviderError, ProviderRequest, ProviderResponse, ToolCall
from .http import Transport, request_json, urllib_transport
from .schema import compact_schema

DEFAULT_URL = "http://127.0.0.1:11434"


def is_local(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OllamaProvider:
    name = "ollama"
    kind = "real"

    def __init__(self, base_url: str, model: str, *, transport: Transport | None = None, max_retries: int = 1,
                 timeout_s: float = 120.0, temperature: float | None = None, num_ctx: int | None = None,
                 keep_alive: str | None = None, num_thread: int | None = None) -> None:
        if not model:
            raise ProviderError("provider_not_configured")
        self.base = base_url.rstrip("/")
        self.model = model
        self.external = not is_local(self.base)  # a remote Ollama server means data leaves this machine
        self.timeout_s = timeout_s
        self._transport = transport or urllib_transport
        self._max_retries = max_retries
        self._temperature = temperature
        # 0.5 light mode: a short context window and early unloading keep RAM free on a 16 GB laptop without GPU
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive
        self._num_thread = num_thread

    def build_body(self, request: ProviderRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages += [{"role": m.role, "content": m.content} for m in request.messages]
        for trace in request.rounds:
            messages.append({"role": "assistant", "content": trace.text or "",
                             "tool_calls": [{"function": {"name": c.name, "arguments":
                                                          c.arguments if isinstance(c.arguments, dict) else {}}}
                                            for c in trace.calls]})
            for result in trace.results:
                messages.append({"role": "tool", "content": json.dumps(result.for_model(), ensure_ascii=False)})
        options: dict[str, Any] = {"num_predict": request.max_output_tokens}
        temperature = request.temperature if request.temperature is not None else self._temperature
        if temperature is not None:
            options["temperature"] = temperature
        if self._num_ctx:
            options["num_ctx"] = self._num_ctx
        if self._num_thread:
            options["num_thread"] = self._num_thread
        body: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False, "options": options}
        if self._keep_alive:
            body["keep_alive"] = self._keep_alive
        if request.tools and request.tool_choice != "none":
            tools = request.tools
            if request.tool_choice not in ("auto", "required"):  # no forced tool choice in Ollama: offer only it
                tools = tuple(t for t in request.tools if t["name"] == request.tool_choice) or request.tools
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": compact_schema(t["input_schema"])}}
                             for t in tools]
        return body

    def parse(self, data: dict[str, Any], round_no: int = 0) -> ProviderResponse:
        """Defensive: any shape a (small, local) model or a broken server may produce becomes either a valid
        response or a ProviderError - never an exception from inside the parser (0.5)."""
        if not isinstance(data, dict) or data.get("error"):
            raise ProviderError("provider_error")
        message = data.get("message")
        if message is None:
            message = {}
        if not isinstance(message, dict):
            raise ProviderError("provider_malformed_response")
        raw_calls = message.get("tool_calls") or []
        if isinstance(raw_calls, dict):
            raw_calls = [raw_calls]  # a single call object instead of a list
        if not isinstance(raw_calls, list):
            raise ProviderError("provider_malformed_response")
        calls = []
        for index, item in enumerate(raw_calls[:32]):
            fn = item.get("function") if isinstance(item, dict) else None
            if not isinstance(fn, dict):
                fn = {}
            name = fn.get("name")
            arguments: Any = fn.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except json.JSONDecodeError:
                    arguments = {"__unparseable_arguments__": True}
            # a non-string name or non-object arguments are passed on as they are: the policy refuses them
            calls.append(ToolCall(id=f"ollama_{round_no}_{index}", name=name if isinstance(name, str) else
                                  ("" if name is None else repr(name)[:60]), arguments=arguments))
        content = message.get("content")
        text = (content.strip() if isinstance(content, str) else "") or None
        if not calls and not text:
            raise ProviderError("provider_empty_response")
        try:
            input_tokens = max(0, int(data.get("prompt_eval_count") or 0))
            output_tokens = max(0, int(data.get("eval_count") or 0))
        except (TypeError, ValueError):
            input_tokens = output_tokens = 0
        model = data.get("model") if isinstance(data.get("model"), str) else self.model
        return ProviderResponse(text=text, tool_calls=tuple(calls), input_tokens=input_tokens,
                                output_tokens=output_tokens, model=model)

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        data = await request_json(self._transport, "POST", f"{self.base}/api/chat",
                                  {"Content-Type": "application/json; charset=utf-8"}, self.build_body(request),
                                  timeout=self.timeout_s, max_retries=self._max_retries)
        try:
            return self.parse(data, request.round)
        except ProviderError:
            raise
        except (AttributeError, TypeError, ValueError, KeyError, IndexError):
            raise ProviderError("provider_malformed_response") from None  # 0.5: never crash on a reply

    async def check(self) -> dict[str, Any]:
        """Connection test without generating anything: list the locally installed models."""
        data = await request_json(self._transport, "GET", f"{self.base}/api/tags", {}, None, timeout=10.0,
                                  max_retries=0)
        names = [m.get("name") for m in (data or {}).get("models", []) if isinstance(m, dict)]
        return {"reachable": True, "model_available": self.model in names or f"{self.model}:latest" in names,
                "local_models": names[:30], "external": self.external}
