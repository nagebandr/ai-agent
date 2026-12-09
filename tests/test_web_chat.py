import json
import os
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ai_agent.core.agent import Agent
from ai_agent.core.instructions import Instructions
from ai_agent.core.store import Store
from ai_agent.interfaces import web
from ai_agent.tools.native import NativeTools


class WebChatTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict(os.environ, {"AI_AGENT_STATE_DIR": directory.name}):
            self.root = Path(directory.name)
            self.store = Store(self.root)

    def test_context_only_uses_the_latest_regular_model_call(self):
        job = self.store.submit(".", "Проверь", "web", 1)

        def run(row, history, memory, summary):
            for prompt, reply, compaction in ((60, 15, False), (90, 20, False), (20, 10, True)):
                self.store.record(row["trace"], {
                    "kind": "llm", "compaction": compaction, "window": 32768, "duration_ms": 500,
                    "usage": {
                        "prompt_tokens": prompt, "completion_tokens": reply,
                        "total_tokens": prompt + reply, "estimated": compaction,
                    },
                })
            self.store.record(row["trace"], {"kind": "task", "duration_ms": 1250})
            return "Готово", history, summary

        self.store.drain(run)
        result = self.store.get(job, activity=True)
        self.assertNotIn("token_usage", result)
        self.assertEqual(result["duration_ms"], 1250)
        self.assertEqual(result["generation_speed"], {"tokens_per_second": 40, "estimated": True})
        self.assertEqual(self.store.chat_jobs(1, activity=True)[0]["generation_speed"], result["generation_speed"])
        self.assertEqual(result["context"], {"window": 32768, "used": 110, "estimated": False})

    def test_running_timestamp_is_persisted_when_worker_starts_job(self):
        job = self.store.submit(".", "Проверь", "web", 1)
        self.assertIsNone(self.store.get(job)["started_at"])

        def run(row, history, memory, summary):
            running = self.store.get(job, activity=True)
            self.assertEqual(running["status"], "running")
            self.assertEqual(running["started_at"], 1234.5)
            self.assertEqual(self.store.chat_jobs(1, activity=True)[0]["started_at"], 1234.5)
            return "Готово", history, summary

        with patch("ai_agent.core.store.time", return_value=1234.5):
            self.store.drain(run)
        finished = self.store.get(job)
        self.assertEqual((finished["status"], finished["started_at"]), ("done", 1234.5))

    def test_skill_request_and_progress_are_saved_before_tool_returns(self):
        job = self.store.submit(".", "Расписание", "web", 1)
        observed = []
        native = Mock()
        native.skill_for_tool.return_value = "jra-racing"

        def run(row, history, memory, summary):
            native.call.side_effect = lambda *_: (
                observed.extend(self.store.get(job, activity=True)["skill_calls"])
                or {"status": "not_found", "items": []}
            )
            def record_skill(call_id, data):
                self.store.record_skill_call(row["trace"], call_id, data)

            agent = Agent(None, native, None, 4096, Mock(), record_skill=record_skill)
            agent.call_tool({
                "id": "call", "function": {
                    "name": "jra_result", "arguments": json.dumps({"name": "Japan Cup", "year": 2026}),
                },
            }, {"jra_result"}, {}, 1000)
            return "Готово", history, summary

        self.store.drain(run)
        self.assertEqual([call["status"] for call in observed], ["running"])
        calls = self.store.chat_jobs(1, activity=True)[0]["skill_calls"]
        self.assertEqual(calls, [{
            "skill": "jra-racing", "tool": "jra_result", "status": "error",
            "request": {"name": "Japan Cup", "year": 2026},
            "result": {"status": "not_found", "items": []},
        }])

    def test_skill_details_record_only_markdown_files_successfully_opened(self):
        directory = self.root / "skills" / "jra-racing"
        references = directory / "references"
        references.mkdir(parents=True)
        (directory / "SKILL.md").write_text("---\nname: jra-racing\ndescription: JRA\n---\nRead FAQ.")
        (references / "symbols.md").write_text("Margin symbols")
        (self.root / "notes.md").write_text("Regular workspace notes")
        native = NativeTools(Instructions(self.root, None), self.root, None, "sh")
        job = self.store.submit(".", "Объясни обозначение", "web", 1)

        def run(row, history, memory, summary):
            def record_skill(call_id, data):
                self.store.record_skill_call(row["trace"], call_id, data)

            agent = Agent(None, native, None, 4096, Mock(), record_skill=record_skill)
            for tool, arguments in (
                ("load_skill", {"name": "jra-racing"}),
                ("read_file", {"path": "skills/jra-racing/SKILL.md"}),
                ("read_file", {"path": "skills/jra-racing/references/missing.md"}),
                ("read_file", {"path": "notes.md"}),
                ("read_file", {"path": "skills/jra-racing/references/symbols.md"}),
            ):
                agent.call_tool({
                    "id": tool, "function": {"name": tool, "arguments": json.dumps(arguments)},
                }, {"load_skill", "read_file"}, {}, 1500)
            return "Готово", history, summary

        self.store.drain(run)
        calls = self.store.get(job, activity=True)["skill_calls"]
        self.assertEqual([call["status"] for call in calls], ["ok", "ok", "error", "ok"])
        self.assertEqual([call["skill"] for call in calls], ["jra-racing"] * 4)
        self.assertEqual([call.get("opened_markdown") for call in calls], [
            "skills/jra-racing/SKILL.md", "skills/jra-racing/SKILL.md",
            None, "skills/jra-racing/references/symbols.md",
        ])

    def test_delete_routes_protect_active_work_and_keep_other_chat(self):
        second = self.store.new_chat()
        first_job = self.store.submit(".", "Первый", "web", 1)
        second_job = self.store.submit(".", "Второй", "web", second)

        def run(row, history, memory, summary):
            self.store.record_skill_call(row["trace"], "example", {"status": "ok"})
            return "Ответ", history, summary

        def request(handler, method, path):
            instance = object.__new__(handler)
            instance.path = path
            instance.local = lambda: True
            instance.send = Mock()
            getattr(instance, method)()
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
                for prefix in ("/chats/", "/jobs/"):
                    for value in ("0", "x", str(2**63)):
                        self.assertEqual(request(server.handler, "do_GET", prefix + value)[0], 404)
                self.assertEqual(request(server.handler, "do_GET", f"/jobs/{first_job}")[0], 200)
                self.assertEqual(request(server.handler, "do_GET", f"/chats/{second}")[0], 200)
                def delete(path):
                    return request(server.handler, "do_DELETE", path)

                self.assertEqual(delete("/chats")[0], 409)
                self.store.drain(run)
                self.assertEqual(delete("/chats/1"), (200, {"deleted": 1}))
                self.assertIsNone(self.store.get(first_job))
                self.assertTrue(self.store.get(second_job, activity=True)["skill_calls"])
                self.assertEqual(delete("/chats"), (200, {"deleted": 1}))
                self.assertEqual(self.store.list_chats(), [])
                with closing(self.store.open()) as db:
                    for table in ("jobs", "memory", "state", "skill_calls"):
                        self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

        with patch.object(web, "ThreadingHTTPServer", Server), patch.object(web, "Thread"), patch("builtins.print"):
            web.serve(self.store, run, ".", 8765)
        with patch.dict(os.environ, {"AI_AGENT_STATE_DIR": str(self.store.directory.parent)}):
            self.assertEqual(Store(self.root).list_chats(), [])
        job = self.store.submit(".", "Новый", "cli")
        self.assertGreater(job, second_job)
        self.assertGreater(self.store.list_chats()[0]["id"], second)
