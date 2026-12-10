"""Prepare local llama.cpp instances before sending requests through LiteLLM."""

import json
from http.client import HTTPException
from time import monotonic, sleep
from urllib.request import ProxyHandler, Request, build_opener

from .gateway import GatewayError


class ModelRouter:
    def __init__(self, url):
        self.url = url.rstrip("/")
        self.http = build_opener(ProxyHandler({}))

    def _request(self, path, *, timeout, payload=None):
        request = Request(
            self.url + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with self.http.open(request, timeout=timeout) as response:
            return json.load(response)

    def _state(self, model):
        result = self._request("/models", timeout=2)
        for entry in result["data"]:
            if entry["id"] == model:
                return entry.get("status", {}).get("value")
        return None

    def prepare(self, model, switching):
        try:
            state = self._state(model)
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
            # A standalone model server or a custom gateway can serve requests without a router.
            return
        if state not in {"unloaded", "loading"}:
            return

        with switching(model):
            try:
                deadline = monotonic() + 120
                if state == "unloaded":
                    self._request("/models/load", payload={"model": model}, timeout=20)
                while monotonic() < deadline:
                    state = self._state(model)
                    if state == "loaded":
                        return
                    if state != "loading":
                        raise GatewayError(f"Роутер не загрузил модель {model}. Проверьте журнал llama.cpp.")
                    sleep(0.25)
            except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as error:
                raise GatewayError(f"Сбой при загрузке модели {model}. Проверьте журнал llama.cpp.") from error
            raise GatewayError(f"Истекло время загрузки модели {model}.")
