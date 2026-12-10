import unittest
from http.client import BadStatusLine
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_agent.core.agent import SUMMARY_PROMPT, Agent
from ai_agent.core.generation import COMPACTION_MAX_TOKENS, estimate
from ai_agent.core.telemetry import Trace


class Gateway:
    model = "test"

    def __init__(self):
        self.requests = []

    def chat(self, messages, tools, *, max_tokens):
        self.requests.append((messages, tools, max_tokens))
        summary = messages[0]["content"] == SUMMARY_PROMPT
        content = f"summary-{len(self.requests)}" if summary else "answer"
        return {"role": "assistant", "content": content}, {}


class ContextTests(unittest.TestCase):
    def test_optional_trace_export_cannot_replace_task_result(self):
        job = {"id": 1, "trace": "test"}
        for endpoint, error in (("invalid-url", None), ("http://example.test", BadStatusLine("broken"))):
            with self.subTest(endpoint=endpoint):
                store = Mock()
                trace = Trace(store, job, endpoint)
                trace.record("task", 0)
                with patch("ai_agent.core.telemetry.urlopen", side_effect=error):
                    trace.export()
                self.assertEqual(store.record.call_args.args, ("test", {
                    "kind": "otlp_error", "error": type(error).__name__ if error else "ValueError",
                }))

    def test_large_history_is_compacted_in_order_and_output_is_reserved(self):
        gateway = Gateway()
        native = SimpleNamespace(
            definitions=list,
            cwd=None,
            skills={},
            instructions=SimpleNamespace(system=lambda *_: "test"),
        )
        agent = Agent(gateway, native, None, 1024, lambda *_args, **_fields: None)
        history = [
            {"role": "user", "content": "Начало " + '"пример"' * 700},
            {"role": "assistant", "content": "Конец старого обмена"},
            {"role": "user", "content": "Недавний вопрос"},
            {"role": "assistant", "content": "Недавний ответ"},
        ]
        answer, remaining, summary = agent.run("Продолжи", history, "", "Было резюме")

        calls = gateway.requests[:-1]
        self.assertGreater(len(calls), 1)
        chunks = []
        for index, (messages, tools, maximum) in enumerate(calls):
            self.assertEqual(maximum, COMPACTION_MAX_TOKENS)
            self.assertLessEqual(
                estimate([messages, tools]), agent.limits.input_limit(maximum)
            )
            summary_input, chunk = messages[-1]["content"].split("\n\nДиалог:\n", 1)
            expected = f"summary-{index}" if index else "Было резюме"
            self.assertIn(expected, summary_input)
            chunks.append(chunk)
        self.assertEqual(
            "".join(chunks),
            "\n".join(
                f"{message['role']}: {message['content']}" for message in history[:2]
            ),
        )
        self.assertEqual(answer, "answer")
        self.assertEqual(remaining, history[2:])
        self.assertIn(summary, gateway.requests[-1][0][1]["content"])
        messages, tools, maximum = gateway.requests[-1]
        self.assertEqual(maximum, agent.limits.input_limit() - estimate([messages, tools]))

    def test_regular_generation_uses_available_window_and_workspace_budget(self):
        messages = [{"role": "user", "content": "Ответь подробно"}]
        size = estimate([messages, None])
        gateway = Gateway()
        agent = Agent(gateway, None, None, 32768, lambda *_args, **_fields: None)
        agent.chat(messages)
        self.assertEqual(gateway.requests[-1][2], agent.limits.input_limit() - size)
        self.assertGreater(gateway.requests[-1][2], 2048)

        agent = Agent(gateway, None, None, 32768, lambda *_args, **_fields: None,
                      budget=size + 3500, spent=500)
        agent.chat(messages)
        self.assertEqual(gateway.requests[-1][2], 3000)
