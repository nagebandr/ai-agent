import json
import socket
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from ai_agent.tools import web_skill
from ai_agent.core.agent import Agent
from ai_agent.core.instructions import Instructions
from ai_agent.tools.native import NativeTools


SEARCH_HTML = b"""<div class="result">
<a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.org%2F">Example</a>
<p class="result__snippet">Example snippet</p></div>"""


class WebSkillTests(unittest.TestCase):
    def test_agent_dispatches_search_and_reads_a_page(self):
        calls = [
            ("search_web", {"query": "example"}),
            ("fetch_page_content", {"url": "https://example.org/", "max_chars": 9}),
        ]
        replies = []

        class Gateway:
            model = "test"

            def chat(_, messages, tools, *, max_tokens):
                if messages[-1]["role"] == "tool":
                    replies.append(json.loads(messages[-1]["content"]))
                if not calls:
                    return {"role": "assistant", "content": "Example"}, {}
                name, arguments = calls.pop(0)
                self.assertIn(name, {entry["function"]["name"] for entry in tools})
                return {"role": "assistant", "content": None, "tool_calls": [{
                    "id": name, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }]}, {}

        html = b"<main><h1>Example</h1><p>Body text.</p></main>"
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            skill = root / "skills" / "web-search"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: web-search\ndescription: Search.\n---\nSearch.")
            native = NativeTools(Instructions(root, None), root, None, "sh")
            with (
                patch.dict("sys.modules", {"ddgs": None}),
                patch.object(web_skill, "_read_page", side_effect=[
                    (web_skill.SEARCH_URL, SEARCH_HTML, "text/html", "utf-8"),
                    ("https://example.org/", html, "text/html", "utf-8"),
                ]),
            ):
                answer, _, _ = Agent(Gateway(), native, None, 4096, Mock()).run(
                    "Найди Example", [], "", ""
                )
        self.assertEqual(answer, "Example")
        self.assertEqual(replies[0][0]["href"], "https://example.org/")
        self.assertEqual(replies[1]["content"], "# Example")
        self.assertEqual(replies[1]["next_offset"], 9)

    def test_agent_logs_search_validation_and_http_attempt_without_query(self):
        root = Path(__file__).resolve().parents[1]
        native = NativeTools(Instructions(root, None), root, None, "sh")
        record = Mock()
        agent = Agent(None, native, None, 4096, record)
        query = "private query"

        def call(**settings):
            agent.call_tool({
                "id": "search", "function": {
                    "name": "search_web", "arguments": json.dumps({"query": query, **settings}),
                },
            }, {"search_web"}, {}, 500)
            fields = record.call_args.kwargs
            self.assertNotIn(query, json.dumps(fields))
            return fields["search"]

        invalid = call(region="Japan")
        self.assertEqual(invalid["parameters"]["region"], "Japan")
        self.assertEqual(invalid["attempts"], [])
        self.assertIn("Регион", invalid["error_detail"])

        with (
            patch.dict("sys.modules", {"ddgs": None}),
            patch.object(web_skill, "_read_page", side_effect=web_skill.PageStatusError(202)) as read,
        ):
            no_provider = call(page=2)
            self.assertEqual(no_provider["attempts"], [])
            self.assertIn("ddgs", no_provider["error_detail"])
            read.assert_not_called()
            failed = call()
        self.assertEqual(failed["query_length"], len(query))
        self.assertEqual(failed["attempts"][0]["route"], "duckduckgo")
        self.assertEqual(failed["attempts"][0]["http_status"], 202)

    def test_search_normalizes_russian_region_before_calling_provider(self):
        ddgs = Mock(return_value=Mock(text=Mock(return_value=[{"href": "https://example.org/"}])))
        with patch.dict("sys.modules", {
            "ddgs": SimpleNamespace(DDGS=ddgs),
            "ddgs.exceptions": SimpleNamespace(DDGSException=RuntimeError),
        }):
            for region in ("ru", "ru-RU", " RU_RU "):
                with self.subTest(region=region):
                    diagnostics = {}
                    self.assertTrue(web_skill.search_web("example", region=region, diagnostics=diagnostics))
                    self.assertEqual(ddgs.return_value.text.call_args.kwargs["region"], "ru-ru")
                    self.assertEqual(diagnostics["parameters"]["region"], region)
                    self.assertEqual(diagnostics["effective_region"], "ru-ru")

    def test_ddgs_gets_search_parameters(self):
        ddgs = Mock(return_value=Mock(text=Mock(return_value=[
            {"title": "Example", "body": "Example snippet", "href": "https://example.org/"},
        ])))
        with patch.dict("sys.modules", {
            "ddgs": SimpleNamespace(DDGS=ddgs),
            "ddgs.exceptions": SimpleNamespace(DDGSException=RuntimeError),
        }):
            result = web_skill.search_web("example", backend="bing", timelimit="w", page=2)
        self.assertEqual(result[0]["title"], "Example")
        ddgs.return_value.text.assert_called_once_with(
            "example", region="ru-ru", safesearch="moderate", timelimit="w",
            max_results=5, page=2, backend="bing",
        )

    def test_redirect_is_checked_before_opening_second_connection(self):
        dns = [
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))],
        ]
        response = Mock(status=302)
        headers = Message()
        headers["Location"] = "http://localhost/internal"
        response.getheader.side_effect = headers.get
        connection = MagicMock()
        connection.getresponse.return_value.__enter__.return_value = response
        with (
            patch.object(web_skill.socket, "getaddrinfo", side_effect=dns),
            patch.object(web_skill, "HTTPSConnection", return_value=connection) as https,
            patch.object(web_skill, "HTTPConnection") as http,
            self.assertRaisesRegex(ValueError, "Локальные"),
        ):
            web_skill.fetch_page_content("https://example.org/")
        https.assert_called_once()
        http.assert_not_called()

    def test_request_uses_only_the_validated_address(self):
        dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        response = Mock(status=200, headers=Message())
        response.headers["Content-Type"] = "text/plain"
        response.read.return_value = b"public text"
        connection = MagicMock()
        connection.getresponse.return_value.__enter__.return_value = response

        def request(*args, **kwargs):
            connection._create_connection(("example.org", 443), 8, None)

        connection.request.side_effect = request
        with (
            patch.object(web_skill.socket, "getaddrinfo", return_value=dns),
            patch.object(web_skill.socket, "create_connection") as connect,
            patch.object(web_skill, "HTTPSConnection", return_value=connection),
        ):
            self.assertEqual(web_skill.fetch_page_content("https://example.org/")["content"], "public text")
        connect.assert_called_once_with(("93.184.216.34", 443), 8, None)
