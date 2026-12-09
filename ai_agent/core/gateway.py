import json
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import Request, urlopen


REQUEST_TIMEOUT_SECONDS = 120


class GatewayError(Exception):
    pass


@dataclass(frozen=True)
class GatewayClient:
    url: str
    model: str
    api_key: str | None = None

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        *,
        max_tokens: int | None = None,
    ) -> tuple[dict, dict]:
        if max_tokens is not None and (type(max_tokens) is not int or max_tokens < 1):
            raise ValueError("max_tokens должен быть положительным целым числом.")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model, "messages": messages}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
        try:
            request = Request(
                f"{self.url.rstrip('/')}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
            )
            with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                result = json.load(response)
            choice = result["choices"][0]
            raw = choice["message"]
            message = {"role": "assistant", "content": raw.get("content")}
            if choice.get("finish_reason") == "length":
                message["finish_reason"] = "length"
            if raw.get("tool_calls"):
                message["tool_calls"] = raw["tool_calls"]
            usage = result.get("usage") or {}
            timings = result.get("timings")
            if isinstance(timings, dict):
                speed = timings.get("predicted_per_second")
                if type(speed) in (int, float) and 0 < speed < float("inf"):
                    usage = {**usage, "generation_tps": speed}
            return message, usage
        except HTTPError as error:
            raise GatewayError(f"HTTP {error.code}. Проверьте логи LiteLLM.") from error
        except OSError as error:
            raise GatewayError(f"Ошибка соединения с {self.url}: {error}") from error
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise GatewayError("Проверьте адрес шлюза и формат его ответа.") from error
