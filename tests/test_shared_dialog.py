import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_agent.core.store import Store
from ai_agent.interfaces.telegram import TelegramBot, TelegramError


class BotAPI:
    bot_id = "123"

    def __init__(self):
        self.sent = []
        self.fail_at = None

    def request(self, method, **payload):
        if self.fail_at == len(self.sent):
            raise TelegramError(429, 1)
        self.sent.append((method, payload))


class SharedDialogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        state = patch.dict(os.environ, {"AI_AGENT_STATE_DIR": directory.name})
        state.start()
        self.addCleanup(state.stop)
        self.store = Store(self.root)

    @staticmethod
    def update(text, number=1, owner=42, kind="private"):
        return {
            "update_id": number,
            "message": {
                "message_id": number,
                "chat": {"type": kind, "id": owner},
                "from": {"id": owner},
                "text": text,
            },
        }

    def test_cli_telegram_web_share_queue_and_reopened_history(self):
        api = BotAPI()
        chat = self.store.new_chat()
        telegram = TelegramBot(api, self.store, ".", 42, chat)
        first = self.store.submit(".", "CLI: кедр", "cli", chat)
        telegram.accept(self.update("Telegram: узнал"))
        telegram.accept(self.update("Telegram: повтор с тем же ID"))
        telegram.accept(self.update("Посторонний", number=2, owner=99))
        telegram.accept(self.update("Группа", number=3, kind="group"))
        last = self.store.submit(".", "Web: продолжи", "web", chat)
        seen = []

        def run(job, history, memory, summary):
            seen.append(
                (job["source"], [m["content"] for m in history if m["role"] == "user"])
            )
            return "Готово", history, summary

        Store(self.root).drain(run)
        telegram.deliver()
        self.assertEqual(last - first, 2)
        self.assertEqual(
            seen,
            [
                ("cli", []),
                ("telegram", ["CLI: кедр"]),
                ("web", ["CLI: кедр", "Telegram: узнал"]),
            ],
        )
        self.assertEqual(api.sent[0][1]["text"], f"Чат №{chat}\n\nГотово")
        self.assertEqual(len(api.sent), 1)

    def test_delivery_resumes_after_partial_send(self):
        api = BotAPI()
        bot = TelegramBot(api, self.store, ".", 42)
        bot.accept(self.update("Напиши длинный ответ"))
        self.store.drain(
            lambda _job, history, _memory, summary: ("🌲" * 4500, history, summary)
        )
        api.fail_at = 1
        with self.assertRaises(TelegramError):
            bot.deliver()
        api.fail_at = None
        restarted = TelegramBot(api, Store(self.root), ".", 42)
        restarted.deliver()
        restarted.deliver()
        self.assertEqual(len(api.sent), 3)
        self.assertEqual(
            "".join(item[1]["text"] for item in api.sent), "Чат №1\n\n" + "🌲" * 4500
        )

    def test_recall_uses_matching_excerpt_and_excludes_other_chats_and_recent_turns(
        self,
    ):
        def run(job, history, _memory, summary):
            # Simulate the worker returning a compacted short-term history.
            return ("Несвязанный текст " * 70) + job["prompt"], [], summary

        self.store.submit(".", "Сапфировый маркер", "cli", 1)
        self.store.submit(".", "Сапфировый недавний", "web", 1)
        other = self.store.new_chat()
        self.store.submit(".", "Сапфировый чужой", "cli", other)
        self.store.drain(run)
        history, memory, _ = Store(self.root).conversation("сапфировый", 1)
        self.assertEqual(len(history), 2)
        self.assertIn("Сапфировый маркер", memory)
        self.assertNotIn("недавний", memory)
        self.assertNotIn("чужой", memory)
