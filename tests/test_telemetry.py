import json
import unittest

from ai_agent.agent import Agent, Completion, Tool
from ai_agent.telemetry import JsonFormatter


class ToolGateway:
    def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return Completion(
                {"role": "assistant", "content": "private-answer"}, "stop"
            )
        return Completion(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "type": "function",
                        "id": "test-call",
                        "function": {
                            "name": "demo",
                            "arguments": '{"text":"private-argument"}',
                        },
                    }
                ],
            },
            "tool_calls",
        )


class TelemetryTests(unittest.TestCase):
    def test_log_events_include_safe_metadata_only(self):
        def fail(arguments):
            raise RuntimeError(arguments["text"])

        tool = Tool("demo", "Test tool.", {"type": "object"}, fail)
        with self.assertLogs("ai_agent.telemetry", level="INFO") as captured:
            Agent(ToolGateway(), [tool]).run(
                [{"role": "user", "content": "private-prompt"}]
            )

        formatter = JsonFormatter()
        lines = [formatter.format(record) for record in captured.records]
        self.assertNotIn("private-", "\n".join(lines))
        tool_event, run_event = map(json.loads, lines)
        self.assertEqual(tool_event["event"], "tool.call")
        self.assertEqual(tool_event["tool.name"], "demo")
        self.assertEqual(tool_event["error.type"], "tool_failed")
        self.assertEqual(tool_event["status"], "error")
        self.assertGreaterEqual(tool_event["duration_ms"], 0)
        self.assertEqual(run_event["event"], "agent.run")
        self.assertEqual(run_event["status"], "ok")
        self.assertEqual(run_event["model_steps"], 2)
