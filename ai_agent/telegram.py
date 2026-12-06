"""Telegram transport for the shared workspace queue."""

import json
import re
import sys
from http.client import HTTPException
from threading import Event, Thread
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

POLL_SECONDS = 5
MESSAGE_CHARS = 2000  # Fits the Bot API limit even for UTF-16 surrogate pairs.
HELP = "Отправьте текст, чтобы добавить задачу в общий диалог с CLI и вебом. /help — справка."


class TelegramError(OSError):
    def __init__(self, status=None, retry_after=0):
        super().__init__(
            f"Telegram Bot API: HTTP {status}."
            if status
            else "Telegram Bot API недоступен."
        )
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self):
        return self.status is None or self.status == 429 or self.status >= 500


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TelegramClient:
    def __init__(self, token):
        if not re.fullmatch(r"[1-9][0-9]*:[A-Za-z0-9_-]+", token):
            raise ValueError("Укажите токен бота в AI_AGENT_TELEGRAM_TOKEN.")
        self.bot_id = token.split(":", 1)[0]
        self._url = f"https://api.telegram.org/bot{token}"
        self._http = build_opener(_NoRedirect())

    def request(self, method, **payload):
        req = Request(
            f"{self._url}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._http.open(req, timeout=POLL_SECONDS + 15) as response:
                body = json.load(response)
            if isinstance(body, dict) and body.get("ok") and "result" in body:
                return body["result"]
        except HTTPError as exc:
            retry_after = 0
            with exc:
                if exc.code == 429:
                    try:
                        retry_after = int(json.load(exc)["parameters"]["retry_after"])
                    except (ValueError, KeyError, TypeError, OSError):
                        pass
            raise TelegramError(exc.code, retry_after) from None
        except (URLError, OSError, HTTPException, ValueError):
            raise TelegramError() from None
        raise TelegramError()


class TelegramBot:
    def __init__(self, client, store, cwd, owner, chat_id=None):
        if owner < 1:
            raise ValueError(
                "AI_AGENT_TELEGRAM_OWNER_ID должен быть положительным числовым ID."
            )
        self.client = client
        self.store = store
        self.cwd = cwd
        self.owner = owner
        self.chat_id = chat_id
        self.stream = f"{client.bot_id}:{owner}"

    def accept(self, update):
        message = update.get("message", {})
        chat = message.get("chat", {})
        sender = message.get("from", {})
        text = message.get("text")
        if (
            chat.get("type") != "private"
            or chat.get("id") != self.owner
            or sender.get("id") != self.owner
            or not isinstance(text, str)
            or not text.strip()
        ):
            return
        if text.strip().startswith("/"):
            target = (
                f"Чат №{self.chat_id}."
                if self.chat_id
                else "Используется последний созданный чат."
            )
            options = {"reply": f"{HELP}\n{target}"}
        else:
            options = {"prompt": text}
        self.store.accept_telegram(
            self.stream,
            update["update_id"],
            message["message_id"],
            self.cwd,
            self.chat_id,
            **options,
        )

    def deliver(self):
        while delivery := self.store.telegram_pending(self.stream):
            reply = delivery["reply"]
            if reply is None:
                answer = (
                    "Ошибка при выполнении задачи. Подробности доступны в истории чата."
                )
                if delivery["status"] == "done":
                    answer = delivery["answer"]
                reply = f"Чат №{delivery['chat_id']}\n\n{answer}"
            start = delivery["sent_chars"]
            end = min(start + MESSAGE_CHARS, len(reply))
            try:
                self.client.request(
                    "sendMessage",
                    chat_id=self.owner,
                    text=reply[start:end],
                    reply_parameters={
                        "message_id": delivery["message_id"],
                        "allow_sending_without_reply": True,
                    },
                )
            except TelegramError as exc:
                if exc.status not in {400, 403}:
                    raise
                # The durable answer is still readable through the other interfaces.
                print(f"Не удалось доставить ответ в Telegram: {exc}", file=sys.stderr)
                end = len(reply)
            self.store.telegram_sent(
                self.stream, delivery["update_id"], end, end == len(reply)
            )

    def serve(self, run):
        stop = Event()
        wake = Event()

        def work():
            while not stop.is_set():
                wake.clear()
                self.store.drain(run)
                wake.wait(0.5)

        Thread(target=work, daemon=True).start()
        offset = None
        try:
            while True:
                try:
                    self.deliver()
                    position = {"offset": offset} if offset is not None else {}
                    updates = self.client.request(
                        "getUpdates",
                        timeout=POLL_SECONDS,
                        limit=20,
                        allowed_updates=["message"],
                        **position,
                    )
                    offset = None
                    for update in updates:
                        self.accept(update)
                        wake.set()
                        offset = update["update_id"] + 1
                except TelegramError as exc:
                    if not exc.retryable:
                        raise
                    print(str(exc), file=sys.stderr)
                    sleep(max(2, exc.retry_after))
        finally:
            stop.set()
            wake.set()
