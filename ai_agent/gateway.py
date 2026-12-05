"""HTTP client for the LiteLLM Proxy Chat Completions endpoint."""

import http.client
import json
import math
import os
from collections.abc import Sequence
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ai_agent.agent import Completion, Message
from ai_agent.telemetry import observe, trace_headers

_RESPONSE_LIMIT = 2 * 1024 * 1024


class GatewayError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LiteLLMGateway:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 65,
        max_completion_tokens: int = 1024,
    ) -> None:
        url = urlsplit(base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "LITELLM_BASE_URL must be an HTTP(S) URL to the proxy API."
            )
        if (
            not api_key
            or not api_key.isascii()
            or not api_key.isprintable()
            or " " in api_key
        ):
            raise ValueError("Set LITELLM_API_KEY to a LiteLLM virtual key.")
        if not model.strip():
            raise ValueError("LITELLM_MODEL must be a non-empty routing alias.")
        if not math.isfinite(timeout) or timeout <= 0 or max_completion_tokens < 1:
            raise ValueError(
                "Gateway timeout and completion token limit must be positive."
            )
        self.endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_completion_tokens = max_completion_tokens
        self._http = build_opener(_NoRedirect())

    @classmethod
    def from_env(cls) -> "LiteLLMGateway":
        return cls(
            os.getenv("LITELLM_BASE_URL", "http://127.0.0.1:4000/v1"),
            os.getenv("LITELLM_API_KEY", ""),
            os.getenv("LITELLM_MODEL", "agent"),
        )

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]
    ) -> Completion:
        with observe("llm.request", model=self.model) as event:
            try:
                completion = self._complete(messages, tools)
            except GatewayError as exc:
                if exc.status_code is not None:
                    event["http.response.status_code"] = exc.status_code
                raise
            event.update(completion.usage or {})
            return completion

    def _complete(
        self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]
    ) -> Completion:
        body = {
            "model": self.model,
            "messages": list(messages),
            "max_completion_tokens": self.max_completion_tokens,
            "stream": False,
        }
        if tools:
            body.update(tools=list(tools), tool_choice="auto")
        request = Request(
            self.endpoint,
            data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                **trace_headers(),
            },
            method="POST",
        )
        try:
            with self._http.open(request, timeout=self.timeout) as response:
                data = response.read(_RESPONSE_LIMIT + 1)
        except HTTPError as exc:
            exc.close()
            raise GatewayError(
                f"LiteLLM Proxy returned HTTP {exc.code}.", status_code=exc.code
            ) from None
        except (URLError, OSError, http.client.HTTPException):
            raise GatewayError(
                "Could not complete the request to LiteLLM Proxy."
            ) from None
        if len(data) > _RESPONSE_LIMIT:
            raise GatewayError("LiteLLM Proxy response is too large.")
        return self._parse_completion(data)

    @staticmethod
    def _parse_completion(data: bytes) -> Completion:
        try:
            response = json.loads(data)
            choice = response["choices"][0]
            message = choice["message"]
            finish_reason = choice["finish_reason"]
            usage = response.get("usage")
            if isinstance(message, dict) and isinstance(finish_reason, str):
                counts = (
                    {
                        key: usage[key]
                        for key in (
                            "prompt_tokens",
                            "completion_tokens",
                            "total_tokens",
                        )
                        if type(usage.get(key)) is int and usage[key] >= 0
                    }
                    if isinstance(usage, dict)
                    else None
                )
                return Completion(message, finish_reason, counts or None)
        except (KeyError, IndexError, TypeError, ValueError, RecursionError):
            pass
        raise GatewayError("LiteLLM Proxy returned an invalid completion.")
