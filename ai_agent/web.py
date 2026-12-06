"""Local asynchronous inbox and usage dashboard."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from .store import MAX_PROMPT_LENGTH

MAX_REQUEST_BYTES = 128000
WORKER_POLL_SECONDS = 0.3

PAGE = """<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AI Agent</title>
<style>
body{font:1rem system-ui;max-width:48rem;margin:3rem auto;padding:0 1rem;color:#20242a}
textarea,pre{box-sizing:border-box;width:100%;padding:1rem;border:1px solid #ccd2d9;border-radius:.5rem}
button{padding:.5rem 1rem;margin:.5rem 0} pre{white-space:pre-wrap;background:#f5f7f9}
</style>
<main><h1>AI Agent</h1>
<form><label for="prompt">Сообщение</label><textarea id="prompt" rows="5" required maxlength="__PROMPT_LENGTH__"></textarea>
<button type="submit">Отправить</button>
<button id="new-chat" type="button">Новый чат</button></form>
<p id="chat-status" role="status"></p>
<section id="jobs" aria-live="polite"></section>
<h2>Расход токенов</h2><div id="usage"></div>
</main>
<script>
const form = document.querySelector('form');
const jobs = document.querySelector('#jobs');
const newChat = document.querySelector('#new-chat');
const submit = form.querySelector('button[type="submit"]');
const chatStatus = document.querySelector('#chat-status');
const states = {pending: 'В очереди', running: 'В работе', failed: 'Ошибка', done: 'Готово'};
async function refresh() {
  const rows = await (await fetch('/usage')).json();
  document.querySelector('#usage').textContent = rows.map(row =>
    row.model + ' · вызовы: ' + row.calls + ' · токены: ' + row.total_tokens
  ).join(' | ') || 'Вызовов пока нет';
}
async function poll(id, output) {
  if (!output.isConnected) return;
  try {
    const result = await (await fetch('/jobs/' + id)).json();
    output.textContent = states[result.status] || result.error;
    if (result.answer) output.textContent += '\\n' + result.answer;
    if (['pending', 'running'].includes(result.status)) setTimeout(() => poll(id, output), 700);
    else await refresh();
  } catch (error) { output.textContent = error.message; }
}
async function post(path, payload) {
  const response = await fetch(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
newChat.onclick = async () => {
  newChat.disabled = true;
  submit.disabled = true;
  chatStatus.textContent = '';
  try {
    const chat = await post('/chats', {});
    jobs.replaceChildren();
    chatStatus.textContent = 'Создан новый чат №' + chat.id + '.';
    document.querySelector('#prompt').focus();
  } catch (error) {
    chatStatus.textContent = error.message;
  } finally {
    newChat.disabled = false;
    submit.disabled = false;
  }
};
form.onsubmit = async event => {
  event.preventDefault();
  if (submit.disabled) return;
  newChat.disabled = true;
  submit.disabled = true;
  const input = document.querySelector('#prompt');
  const prompt = input.value;
  const heading = document.createElement('h2');
  heading.textContent = prompt;
  const output = document.createElement('pre');
  jobs.prepend(heading, output);
  try {
    const result = await post('/jobs', {prompt});
    if (input.value === prompt) input.value = '';
    poll(result.id, output);
  } catch (error) {
    output.textContent = error.message;
  } finally {
    newChat.disabled = false;
    submit.disabled = false;
  }
};
refresh();
</script></html>"""


def serve(store, run, cwd, port):
    stop = Event()
    page = PAGE.replace("__PROMPT_LENGTH__", str(MAX_PROMPT_LENGTH))

    class Handler(BaseHTTPRequestHandler):
        def send(self, code, data, content_type="application/json"):
            body = (data if isinstance(data, str) else json.dumps(data)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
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
            elif self.path == "/usage":
                self.send(200, store.usage())
            elif self.path.startswith("/jobs/") and self.path[6:].isascii() and self.path[6:].isdigit() and len(self.path) < 24:
                job = store.get(int(self.path[6:]))
                self.send(200 if job else 404, job or {"error": "Задача не найдена."})
            else:
                self.send(404, {"error": "Страница не найдена."})

        def do_POST(self):
            if not self.local():
                return
            if self.path not in {"/jobs", "/chats"}:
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
                job = store.submit(cwd, payload["prompt"], "web")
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
