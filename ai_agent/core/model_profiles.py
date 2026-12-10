"""Model routes shared by the web interface and queue workers."""

DEFAULT_MODEL = "qwen3-14b-abliterated"
MODEL_LABELS = {
    DEFAULT_MODEL: "Быстро · 14B",
    "qwen3-30b-a3b": "Баланс · 30B",
    "qwen3.5-35b-a3b": "Сложные задачи · 35B",
}
MODEL_CONTEXT_WINDOW = 16384
