import io
import json
import os
import unittest
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ai_agent.interfaces import web
from ai_agent.tools.agenda import Agenda
from ai_agent.core.agent import Agent
from ai_agent.core.generation import DEFAULT_CONTEXT_WINDOW
from ai_agent.core.instructions import Instructions
from ai_agent.tools.native import NativeTools
from ai_agent.core.store import Store


class TestAgenda(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name).resolve()
        self.root = directory / "workspace"
        self.root.mkdir()
        env = patch.dict(os.environ, {"AI_AGENT_STATE_DIR": str(directory / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.root)
        self.agenda = Agenda(self.store)

    def test_calendar_normalizes_time_and_keeps_events_spanning_midnight(self):
        event = self.agenda.calendar_create(
            "Встреча", "2026-12-06T23:30:00+03:00", "2026-12-07T01:30:00+03:00",
        )
        self.assertEqual(event["starts_at"], "2026-12-06T20:30:00+00:00")
        agenda = Agenda(Store(self.root))
        items = agenda.calendar_list("2026-12-07T00:00:00+03:00", "2026-12-08T00:00:00+03:00")
        self.assertEqual(items["items"], [event])
        outside = agenda.calendar_list("2026-12-07T01:30:00+03:00", "2026-12-08T00:00:00+03:00")
        self.assertEqual(outside["items"], [])
        updated = agenda.calendar_update(event["id"], title="Перенос")
        self.assertEqual(updated, {**event, "title": "Перенос"})
        with self.assertRaises(ValueError):
            agenda.calendar_update(event["id"], ends_at="2026-12-06T20:00:00Z")
        agenda.calendar_delete(event["id"])
        self.assertEqual(agenda.calendar_list("2026-12-06T00:00:00Z")["items"], [])

    def test_invalid_times_and_reminder_arguments_are_rejected(self):
        with self.assertRaises(ValueError):
            self.agenda.calendar_create("Без пояса", "2026-12-06T23:30:00", "2026-12-07T01:30:00")
        with self.assertRaises(ValueError):
            self.agenda.calendar_create("Обратный порядок", "2026-12-07T01:30:00Z", "2026-12-07T00:30:00Z")
        with self.assertRaises(ValueError):
            self.agenda.reminder_create("Два способа", at="2099-01-01T12:00:00Z", in_seconds=60)
        with self.assertRaises(ValueError):
            self.agenda.reminder_create("Прошлое", at="2000-01-01T12:00:00Z")

    @patch("ai_agent.tools.agenda.datetime", wraps=datetime)
    def test_reminder_becomes_due_survives_restart_and_can_be_read(self, clock):
        clock.now.return_value = datetime(2026, 12, 6, 12, tzinfo=UTC)
        event = self.agenda.reminder_create("Проверить отчёт", in_seconds=60)
        cancelled = self.agenda.reminder_create("Отменить", in_seconds=30)
        self.agenda.reminder_cancel(cancelled["id"])
        self.assertEqual(event["due_at"], "2026-12-06T12:01:00+00:00")
        self.assertEqual(self.agenda.reminder_list(due_only=True)["items"], [])
        with self.assertRaises(ValueError):
            self.agenda.reminder_read(event["id"])

        clock.now.return_value = datetime(2026, 12, 6, 12, 1, tzinfo=UTC)
        agenda = Agenda(Store(self.root))
        rows = agenda.reminder_list(due_only=True)["items"]
        self.assertEqual([(row["id"], row["status"]) for row in rows], [(event["id"], "due")])
        for _ in range(2):
            self.assertEqual(agenda.reminder_read(event["id"])["status"], "read")
        self.assertEqual(Agenda(Store(self.root)).reminder_list(due_only=True)["items"], [])

    def test_native_calls_reach_shared_agenda_through_agent(self):
        project = Path(__file__).resolve().parents[1]
        copytree(project / "skills", self.root / "skills")
        for name in ("AGENTS.md", "SYSTEM.md"):
            copy2(project / name, self.root / name)
        native = NativeTools(
            Instructions(self.root, None), self.root, "python:3.12-slim", "sh", agenda=self.agenda,
        )
        calls = iter([
            ("load_skill", {"name": "calendar"}),
            ("calendar", {"action": "create", "title": "Встреча", "starts_at": "2099-01-01T10:00:00Z",
                                 "ends_at": "2099-01-01T11:00:00Z"}),
            ("load_skill", {"name": "reminders"}),
            ("reminders", {"action": "create", "text": "Проверить отчёт", "in_seconds": 60}),
        ])
        results = []

        class Gateway:
            model = "test"

            def chat(_, messages, tools, *, max_tokens):
                if messages[-1]["role"] == "tool":
                    results.append(json.loads(messages[-1]["content"]))
                call = next(calls, None)
                if call is None:
                    return {"role": "assistant", "content": "Записано"}, {}
                name, arguments = call
                self.assertIn(name, {definition["function"]["name"] for definition in tools})
                return {"role": "assistant", "content": None, "tool_calls": [{
                    "id": name, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }]}, {}

        answer, _, _ = Agent(Gateway(), native, None, DEFAULT_CONTEXT_WINDOW, Mock()).run("Добавь записи", [], "", "")
        self.assertEqual(answer, "Записано")
        self.assertEqual(results[1]["title"], "Встреча")
        self.assertEqual(results[3]["status"], "scheduled")
        self.assertEqual(self.agenda.reminder_list()["items"][0]["text"], "Проверить отчёт")

    @patch("ai_agent.tools.agenda.datetime", wraps=datetime)
    def test_web_calendar_and_reminder_routes(self, clock):
        clock.now.return_value = datetime(2026, 12, 6, 12, tzinfo=UTC)
        event = self.agenda.calendar_create("Встреча", "2026-12-06T13:00:00Z", "2026-12-06T14:00:00Z")
        reminder = self.agenda.reminder_create("Пора", in_seconds=1)
        clock.now.return_value = datetime(2026, 12, 6, 12, 1, tzinfo=UTC)

        def request(handler, path, payload=None):
            instance = object.__new__(handler)
            instance.path = path
            instance.local = lambda: True
            instance.send = Mock()
            if payload is None:
                instance.do_GET()
            else:
                body = json.dumps(payload).encode()
                instance.headers = Message()
                instance.headers["Content-Type"] = "application/json"
                instance.headers["Content-Length"] = str(len(body))
                instance.rfile = io.BytesIO(body)
                instance.do_POST()
            return instance.send.call_args.args

        class Server:
            server_port = 8765

            def __init__(self, address, handler):
                self.handler = handler

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def serve_forever(server):
                handler = server.handler
                code, page, _ = request(handler, "/")
                self.assertEqual(code, 200)
                self.assertNotIn("__CONTEXT_WINDOW__", page)
                for asset, mime in (
                    ("/chat.css", "text/css"),
                    ("/chat.js", "text/javascript"),
                    ("/agenda.js", "text/javascript"),
                    ("/logo.png", "image/png"),
                    ("/Putin.png", "image/png"),
                ):
                    code, body, content_type = request(handler, asset)
                    self.assertEqual(code, 200)
                    self.assertTrue(body)
                    self.assertEqual(content_type.split(";")[0], mime)
                self.assertEqual(request(handler, "/agenda/calendar")[1]["items"], [event])
                self.assertEqual(request(handler, "/agenda/calendar?offset=bad")[0], 400)
                self.assertEqual(request(handler, "/agenda/reminders?due=1")[1]["items"][0]["id"], reminder["id"])
                self.assertEqual(request(handler, "/agenda/reminders/read", {"id": reminder["id"]})[0], 200)
                self.assertEqual(request(handler, "/agenda/reminders?due=1")[1]["items"], [])

        with patch.object(web, "ThreadingHTTPServer", Server), patch.object(web, "Thread"), patch("builtins.print"):
            web.serve(self.store, None, ".", 8765)
