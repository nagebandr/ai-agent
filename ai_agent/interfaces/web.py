"""Local asynchronous inbox and usage dashboard."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from markdown_it import MarkdownIt

from ..core.generation import DEFAULT_CONTEXT_WINDOW
from ..core.store import MAX_PROMPT_LENGTH
from ..tools.agenda import Agenda

MAX_REQUEST_BYTES = 128000
WORKER_POLL_SECONDS = 0.3

MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


def web_result(result):
    if result["status"] == "done" and result["answer"]:
        return {**result, "answer_html": MARKDOWN.render(result["answer"])}
    return result


def serve(store, run, cwd, port, context_window=DEFAULT_CONTEXT_WINDOW):
    stop = Event()
    agenda = Agenda(store)
    resources = files("ai_agent").joinpath("resources", "web")
    page = resources.joinpath("index.html").read_text(encoding="utf-8").replace(
        "__PROMPT_LENGTH__", str(MAX_PROMPT_LENGTH)
    ).replace("__CONTEXT_WINDOW__", str(context_window))
    static = {
        "/logo.png": ("images/logo.png", "image/png"),
        "/Putin.png": ("images/Putin.png", "image/png"),
        "/chat.css": ("chat.css", "text/css; charset=utf-8"),
        "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
        "/agenda.js": ("agenda.js", "text/javascript; charset=utf-8"),
    }
    assets = {
        route: (resources.joinpath(*name.split("/")).read_bytes(), content_type)
        for route, (name, content_type) in static.items()
    }

    class Handler(BaseHTTPRequestHandler):
        def send(self, code, data, content_type="application/json"):
            if isinstance(data, bytes):
                body = data
            else:
                body = (data if isinstance(data, str) else json.dumps(data)).encode("utf-8")
                content_type += "; charset=utf-8"
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            hosts = {f"localhost:{http.server_port}", f"127.0.0.1:{http.server_port}"}
            host = self.headers.get("Host")
            if host not in hosts or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
                self.send(403, {"error": "Запрос доступен только локально."})
                return False
            return True

        def do_GET(self):
            if not self.local():
                return
            if self.path == "/":
                self.send(200, page, "text/html")
            elif self.path in assets:
                self.send(200, *assets[self.path])
            elif self.path.startswith("/agenda/"):
                self.get_agenda()
            elif self.path == "/chats":
                self.send(200, store.list_chats())
            elif self.path.startswith("/chats/") and self.path[7:].isascii() and self.path[7:].isdigit() and len(self.path) < 25:
                history = store.chat_jobs(int(self.path[7:]), activity=True)
                if history is None:
                    self.send(404, {"error": "Чат не найден."})
                else:
                    self.send(200, [web_result(result) for result in history])
            elif self.path.startswith("/jobs/") and self.path[6:].isascii() and self.path[6:].isdigit() and len(self.path) < 24:
                job = store.get(int(self.path[6:]), activity=True)
                if job:
                    self.send(200, web_result(job))
                else:
                    self.send(404, {"error": "Задача не найдена."})
            else:
                self.send(404, {"error": "Страница не найдена."})

        def do_DELETE(self):
            if not self.local():
                return
            chat_id = None
            if self.path != "/chats":
                number = self.path.removeprefix("/chats/")
                if not self.path.startswith("/chats/") or not number.isascii() or not number.isdigit() or len(number) > 19:
                    self.send(404, {"error": "Чат не найден."})
                    return
                chat_id = int(number)
                if not 0 < chat_id < 2**63:
                    self.send(404, {"error": "Чат не найден."})
                    return
            try:
                deleted = store.delete_chats(chat_id)
            except ValueError as exc:
                self.send(409, {"error": str(exc)})
                return
            if chat_id is not None and not deleted:
                self.send(404, {"error": "Чат не найден."})
            else:
                self.send(200, {"deleted": deleted})

        def get_agenda(self):
            try:
                request = urlsplit(self.path)
                query = parse_qs(request.query, max_num_fields=10)
                offset = int(query.get("offset", ["0"])[0])
                if request.path == "/agenda/calendar":
                    self.send(200, agenda.calendar_list(
                        query.get("start", [None])[0], query.get("end", [None])[0], offset, web=True,
                    ))
                elif request.path == "/agenda/reminders":
                    self.send(200, agenda.reminder_list(offset, due_only=query.get("due") == ["1"]))
                else:
                    self.send(404, {"error": "Страница не найдена."})
            except ValueError as exc:
                self.send(400, {"error": str(exc)})

        def do_POST(self):
            if not self.local():
                return
            if self.path not in {"/jobs", "/chats", "/agenda/reminders/read"}:
                self.send(404, {"error": "Страница не найдена."})
                return
            if self.headers.get_content_type() != "application/json":
                self.send(415, {"error": "Ожидается JSON."})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_REQUEST_BYTES:
                    raise ValueError("Некорректный размер запроса.")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("Ожидается объект JSON.")
                if self.path == "/chats":
                    self.send(201, {"id": store.new_chat()})
                    return
                if self.path == "/agenda/reminders/read":
                    self.send(200, agenda.reminder_read(payload["id"]))
                    return
                chat_id = payload.get("chat_id")
                if chat_id is not None and (type(chat_id) is not int or not 0 < chat_id < 2**63):
                    raise ValueError("Некорректный номер чата.")
                job = store.submit(cwd, payload["prompt"], "web", chat_id)
                self.send(202, {"id": job})
            except (ValueError, KeyError, TypeError) as exc:
                self.send(400, {"error": str(exc)})

    def work():
        while not stop.is_set():
            store.drain(run)
            stop.wait(WORKER_POLL_SECONDS)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as http:
        worker = Thread(target=work, daemon=True)
        worker.start()
        try:
            print(f"http://127.0.0.1:{http.server_port}", flush=True)
            http.serve_forever()
        finally:
            stop.set()
