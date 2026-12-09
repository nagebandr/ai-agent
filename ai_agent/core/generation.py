"""Context window accounting for model calls."""

import json
from dataclasses import dataclass

DEFAULT_CONTEXT_WINDOW = 32768
MIN_CONTEXT_WINDOW = 1024
CONTEXT_MARGIN = 128
COMPACTION_MAX_TOKENS = 256


def estimate(value) -> int:
    size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    return (size + 2) // 3


@dataclass(frozen=True)
class GenerationLimits:
    window: int = DEFAULT_CONTEXT_WINDOW

    def __post_init__(self):
        if self.window < MIN_CONTEXT_WINDOW:
            raise ValueError(f"Окно контекста должно быть не меньше {MIN_CONTEXT_WINDOW} токенов.")

    def input_limit(self, max_tokens: int = 0) -> int:
        remaining = self.window - CONTEXT_MARGIN - max_tokens
        if remaining < 1:
            raise ValueError("Лимит ответа не оставляет места для входа в окне контекста.")
        return remaining

    @property
    def reply_reserve(self) -> int:
        return min(2048, self.window // 8)
