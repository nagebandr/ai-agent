import copy
import json
import unittest

from ai_agent.agent import Agent, AgentError, Completion, Tool


class FakeGateway:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, tools):
        self.requests.append((copy.deepcopy(messages), tools))
        return next(self.responses)


def call(call_id, name="echo", arguments='{"word":"hello"}'):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def calls(*requested):
    return Completion(
        {"role": "assistant", "content": None, "tool_calls": list(requested)},
        "tool_calls",
    )


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.history = [{"role": "user", "content": "Hello"}]
        self.answer = Completion({"role": "assistant", "content": "Done"}, "stop")
        self.executed = []
        self.tool = Tool("echo", "Echo a word.", {"type": "object"}, self.echo)

    def echo(self, arguments):
        self.executed.append(arguments["word"])
        return arguments["word"]

    def test_native_tool_loop_preserves_order_ids_and_history(self):
        first = calls(call("one"), call("two", arguments='{"word":"world"}'))
        gateway = FakeGateway(first, self.answer)
        result = Agent(gateway, [self.tool]).run(self.history)

        self.assertEqual(self.executed, ["hello", "world"])
        self.assertEqual(result.answer, "Done")
        self.assertEqual(gateway.requests[0][1], [self.tool.definition()])
        sent = gateway.requests[1][0]
        self.assertEqual(sent[1], first.message)
        self.assertEqual([msg["tool_call_id"] for msg in sent[2:]], ["one", "two"])
        self.assertEqual(json.loads(sent[2]["content"]), {"result": "hello"})
        self.assertEqual(result.messages, (*sent[1:], self.answer.message))
        self.assertEqual(len(self.history), 1)

    def test_model_can_recover_from_tool_errors(self):
        first = calls(
            call("a", "missing"),
            call("b", arguments="invalid JSON"),
            call("c", arguments="[]"),
            call("d", arguments="{}"),
        )
        result = Agent(FakeGateway(first, self.answer), [self.tool]).run(self.history)
        self.assertEqual(
            [json.loads(msg["content"])["error"] for msg in result.messages[1:-1]],
            ["unknown_tool", "invalid_arguments", "invalid_arguments", "tool_failed"],
        )

    def test_invalid_or_over_limit_batch_has_no_side_effects(self):
        scenarios = [
            (calls(call("one"), call("one")), {}),
            (calls(call("one"), {}), {}),
            (calls(call("one"), call("two")), {"max_tool_calls": 1}),
            (calls(call("one")), {"max_steps": 1}),
            (Completion(calls(call("one")).message, "length"), {}),
        ]
        for response, limits in scenarios:
            with self.subTest(limits=limits, response=response):
                gateway = FakeGateway(response)
                with self.assertRaises(AgentError):
                    Agent(gateway, [self.tool], **limits).run(self.history)
                self.assertEqual(self.executed, [])
                self.assertEqual(len(gateway.requests), 1)

    def test_text_response_without_tools(self):
        gateway = FakeGateway(self.answer)
        result = Agent(gateway).run(self.history)
        self.assertEqual(result.messages, (self.answer.message,))
        self.assertEqual(gateway.requests[0][1], [])
