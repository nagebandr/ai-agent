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
            return message, result.get("usage") or {}
        except HTTPError as error:
            raise GatewayError(f"HTTP {error.code}. Проверьте логи LiteLLM.") from error
        except OSError as error:
            raise GatewayError(f"Ошибка соединения с {self.url}: {error}") from error
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise GatewayError("Проверьте адрес шлюза и формат его ответа.") from error

    def complete(self, prompt: str, *, max_tokens: int | None = None) -> str:
        message, _ = self.chat([{"role": "user", "content": prompt}], max_tokens=max_tokens)
        content = message["content"]
        if not isinstance(content, str) or not content.strip():
            raise GatewayError("Модель вернула пустой текстовый ответ.")
        return content
