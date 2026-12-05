import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from ai_agent.agent import Agent, Tool
from ai_agent.gateway import GatewayError, LiteLLMGateway


class ChatHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, self.headers, json.loads(body)))
        status, response = self.server.responses.pop(0)
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/redirected")
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

    def log_message(self, format, *args):
        pass


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ChatHandler)
        self.server.requests = []
        self.server.responses = []
        thread = Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}
        )
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.gateway = LiteLLMGateway(
            f"http://127.0.0.1:{self.server.server_port}/v1", "test-key", "agent"
        )

    def test_native_tool_loop_over_http(self):
        tool_request = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "test-call",
                    "type": "function",
                    "function": {"name": "echo", "arguments": '{"text":"Привет"}'},
                }
            ],
        }
        final = {"role": "assistant", "content": "Готово"}
        self.server.responses = [
            (
                200,
                {"choices": [{"message": tool_request, "finish_reason": "tool_calls"}]},
            ),
            (200, {"choices": [{"message": final, "finish_reason": "stop"}]}),
        ]
        tool = Tool("echo", "Echo text.", {"type": "object"}, lambda args: args["text"])
        result = Agent(self.gateway, [tool]).run(
            [{"role": "user", "content": "Привет"}]
        )

        self.assertEqual(result.answer, "Готово")
        path, headers, payload = self.server.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer test-key")
        self.assertEqual(payload["model"], "agent")
        self.assertEqual(payload["tools"], [tool.definition()])
        self.assertEqual(payload["tool_choice"], "auto")
        tool_message = self.server.requests[1][2]["messages"][-1]
        self.assertEqual(tool_message["tool_call_id"], "test-call")
        self.assertEqual(json.loads(tool_message["content"]), {"result": "Привет"})

    def test_usage_and_requests_without_tools(self):
        self.server.responses = [
            (
                200,
                {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "OK"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 2,
                        "completion_tokens": 1,
                        "total_tokens": 3,
                    },
                },
            )
        ]
        self.assertEqual(self.gateway.complete([], []).usage["total_tokens"], 3)
        self.assertNotIn("tools", self.server.requests[0][2])

    def test_http_errors_do_not_echo_response_or_follow_redirects(self):
        for status in (401, 429, 302):
            with self.subTest(status=status):
                self.server.responses.append(
                    (status, {"error": "secret provider detail"})
                )
                with self.assertRaises(GatewayError) as caught:
                    self.gateway.complete([], [])
                self.assertEqual(caught.exception.status_code, status)
                self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(len(self.server.requests), 3)

    def test_missing_completion_is_rejected(self):
        self.server.responses.append((200, {"choices": []}))
        with self.assertRaisesRegex(GatewayError, "invalid completion"):
            self.gateway.complete([], [])
