"""Local asynchronous inbox and usage dashboard."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from .agenda import Agenda
from .store import MAX_PROMPT_LENGTH

MAX_REQUEST_BYTES = 128000
WORKER_POLL_SECONDS = 0.3

PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Госпромпт AI</title>
<style>
:root {
  color-scheme: light;
  --blue: #163f86;
  --ink: #182941;
  --muted: #52667e;
  --line: #d7e2ee;
  --porcelain: #f4f8fc;
}
* { box-sizing: border-box; }
body { margin: 0; color: var(--ink); font: 1rem/1.55 system-ui, sans-serif; }
.app {
  display: grid;
  grid-template-columns: 16.5rem minmax(0, 1fr);
  grid-template-rows: 4.05rem minmax(0, 1fr);
  height: 100vh;
  height: 100dvh;
}
header {
  position: relative;
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: .7rem;
  padding: .4rem 1rem .75rem;
  border-top: .28rem solid transparent;
  border-image: linear-gradient(to right, white 33%, #164495 33% 67%, #bf3542 67%) 1;
  box-shadow: 0 1px var(--line);
  z-index: 2;
}
header::after {
  content: "";
  position: absolute;
  inset: auto 0 0;
  height: .65rem;
  background: var(--gzhel-pattern) repeat-x center / 3.2rem .8rem;
  pointer-events: none;
}
header img { border-radius: .45rem; }
h1 { margin: 0; font-size: 1.125rem; line-height: 1.15; }
aside {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 1rem;
  background: var(--porcelain);
  border-right: 1px solid var(--line);
}
aside h2 { margin: 1rem 0 .35rem; font-size: .82rem; color: var(--muted); }
#chat-list {
  flex: 1 1 auto;
  min-height: 2rem;
  overflow-y: auto;
  padding: .2rem;
  margin: 0 -.2rem .65rem;
  list-style: none;
}
#chat-list button {
  width: 100%;
  text-align: left;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
  border-color: transparent;
  background: transparent;
  color: var(--ink);
  font-weight: 450;
}
#chat-list button:hover:not(:disabled), #chat-list button[aria-current="true"] {
  background: #e3eefb;
  color: var(--blue);
}
#new-chat { width: 100%; text-align: left; background: white; color: var(--blue); border-color: #b5c9e4; }
#new-chat:hover:not(:disabled) { background: #e3eefb; }
.portrait {
  position: absolute;
  inset: 1rem 1rem auto auto;
  width: var(--portrait-width);
  margin: 0;
  padding: .4rem;
  border: 4px double #507ab5;
  border-radius: .85rem;
  background: white;
  box-shadow: 0 .35rem 1rem #163f8618;
}
.portrait-photo { position: relative; width: min(calc(100% - .5rem), 10rem, 30dvh); margin-inline: auto; }
.portrait-photo canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  margin-inline: auto;
  pointer-events: none;
}
.portrait img {
  display: block;
  margin-inline: auto;
  height: auto;
  width: 100%;
  border-radius: .35rem;
  background: var(--porcelain);
  font-size: .55rem;
}
figcaption { padding: .4rem .15rem; text-align: center; font-size: .75rem; line-height: 1.45; }
figcaption a { color: var(--blue); }
.gzhel {
  flex: none;
  height: 2.1rem;
  background: var(--gzhel-pattern) repeat-x center / 8rem 2rem;
}
.portrait .gzhel { height: 1.15rem; background-size: 4.6rem 1.15rem; }
aside > .gzhel { margin: .2rem 0 .65rem; }
details { color: var(--muted); font-size: .8rem; overflow-wrap: anywhere; }
summary { cursor: pointer; }
#usage { max-height: 6rem; overflow-y: auto; margin-top: .35rem; }
main {
  --portrait-width: clamp(8rem, 13vw, 11rem);
  position: relative;
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
  min-height: 0;
  padding-right: calc(var(--portrait-width) + 1rem);
}
#transcript { overflow-y: auto; min-height: 0; }
#jobs, .composer { width: min(100% - 2rem, 47rem); margin-inline: auto; }
#jobs { padding-block: 1.75rem; overflow-wrap: anywhere; }
#jobs:empty::after {
  content: "Начните диалог";
  display: block;
  margin-top: min(20vh, 10rem);
  text-align: center;
  color: var(--blue);
  font: 1.65rem Georgia, serif;
}
article { display: grid; gap: .75rem; margin-bottom: 1.5rem; }
article h2 {
  justify-self: end;
  max-width: 85%;
  margin: 0;
  padding: .65rem .9rem;
  background: #eaf2fd;
  border-radius: .9rem .9rem .25rem .9rem;
  font: inherit;
  white-space: pre-wrap;
}
pre { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
.composer { padding-bottom: max(.85rem, env(safe-area-inset-bottom)); }
.composer .gzhel { height: 1rem; background-size: 4rem 1rem; margin-bottom: .35rem; }
form {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
  gap: .5rem;
  padding: .55rem;
  border: 1px solid #a6bddb;
  border-radius: 1rem;
  box-shadow: 0 .3rem 1rem #163f8612;
}
textarea { display: block; padding: .4rem; background: white; color: inherit; font: inherit; border: 0; resize: none; }
button {
  padding: .5rem .75rem;
  border: 1px solid var(--blue);
  border-radius: .55rem;
  background: var(--blue);
  color: white;
  font: inherit;
  font-weight: 650;
  cursor: pointer;
}
button:hover:not(:disabled) { background: #102d62; }
button:disabled { opacity: .55; cursor: default; }
:focus-visible { outline: 2px solid #b82332; outline-offset: 2px; }
#chat-status { margin: 0 0 .3rem; color: var(--muted); font-size: .85rem; }
#chat-status:empty, #toggle-chats { display: none; }
#open-agenda { margin-left: auto; }
#reminder-alert {
  display: block;
  margin: 0 auto .35rem;
  width: min(100% - 2rem, 47rem);
  text-align: left;
  background: #fff1d5;
  color: #633d0a;
  border-color: #d6b375;
}
#reminder-alert[hidden] { display: none; }
#reminder-alert:hover:not(:disabled) { background: #ffe5ad; }
#agenda-dialog {
  width: min(37rem, calc(100% - 1.5rem));
  max-height: calc(100% - 2rem);
  padding: clamp(.75rem, 4vw, 1.5rem);
  color: var(--ink);
  background: white;
  border: 2px solid #8aafd9;
  border-radius: .85rem;
}
#agenda-dialog::backdrop { background: #18294165; }
#agenda-dialog h2, #agenda-dialog h3 { margin: 0; }
.agenda-bar { display: flex; justify-content: space-between; align-items: center; gap: .5rem; }
.agenda-bar + .agenda-bar { margin-top: .75rem; }
#calendar-days {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  text-align: center;
  gap: .2rem;
  margin-top: .6rem;
}
#calendar-days button { padding: .25rem 0; background: white; color: var(--ink); border-color: var(--line); }
#calendar-days button[aria-pressed="true"] { background: var(--blue); color: white; }
#calendar-days button.has-events { box-shadow: inset 0 -.2rem #cf7a35; }
#calendar-events, #agenda-reminders { padding-left: 1.4rem; overflow-wrap: anywhere; }
#agenda-reminders button { margin-left: .4rem; font-size: .75rem; padding: .2rem .4rem; }
#agenda-status:empty { display: none; }
@media (max-width: 43rem) {
  .app { grid-template-columns: minmax(0, 1fr); }
  #toggle-chats { display: block; }
  header { gap: .4rem; padding-inline: .55rem; }
  header button { font-size: .85rem; padding-inline: .45rem; }
  aside {
    display: none;
    position: fixed;
    inset: 4.05rem auto 0 0;
    width: min(18rem, 88vw);
    z-index: 1;
    box-shadow: .6rem 0 1.5rem #18294130;
  }
  aside.open { display: flex; }
  main { grid-column: 1; grid-template-rows: auto minmax(0, 1fr) auto; padding-right: 0; }
  .portrait {
    position: static;
    justify-self: end;
    width: 7rem;
    margin: .6rem .8rem 0;
  }
  .portrait-photo { width: min(calc(100% - .5rem), 14dvh); }
}
</style>
</head>
<body>
<div class="app">
  <header>
    <img src="/logo.png" alt="" width="36" height="36">
    <h1>Госпромпт AI</h1>
    <button id="open-agenda" type="button">Календарь</button>
    <button id="toggle-chats" type="button" aria-controls="sidebar" aria-expanded="false">Чаты</button>
  </header>
  <aside id="sidebar" aria-labelledby="chats-heading">
    <button id="new-chat" type="button" disabled>＋ Новый чат</button>
    <h2 id="chats-heading">Чаты</h2>
    <ul id="chat-list"></ul>
    <div class="gzhel" aria-hidden="true"></div>
    <details>
      <summary>Расход токенов</summary>
      <div id="usage"></div>
    </details>
  </aside>
  <main aria-label="Чат">
    <figure class="portrait">
      <div class="gzhel" aria-hidden="true"></div>
      <div class="portrait-photo">
        <img src="/Putin.png" alt="Портрет Владимира Путина" width="365" height="547">
        <canvas aria-hidden="true" width="365" height="547"></canvas>
      </div>
      <div class="gzhel" aria-hidden="true"></div>
      <figcaption>Владимир Путин</figcaption>
    </figure>
    <div id="transcript"><div id="jobs" aria-live="polite"></div></div>
    <div class="composer">
      <button id="reminder-alert" type="button" aria-live="polite" hidden></button>
      <div class="gzhel" aria-hidden="true"></div>
      <p id="chat-status" role="status"></p>
      <form>
        <textarea id="prompt" rows="2" required maxlength="__PROMPT_LENGTH__"
                  aria-label="Сообщение" placeholder="Напишите сообщение"></textarea>
        <button type="submit" disabled>Отправить</button>
      </form>
    </div>
  </main>
</div>
<dialog id="agenda-dialog" aria-labelledby="agenda-title">
  <div class="agenda-bar">
    <h2 id="agenda-title">Календарь</h2>
    <button id="close-agenda" type="button">Закрыть</button>
  </div>
  <div class="agenda-bar">
    <button id="prev-month" type="button" aria-label="Предыдущий месяц">‹</button>
    <strong id="calendar-month" aria-live="polite"></strong>
    <button id="next-month" type="button" aria-label="Следующий месяц">›</button>
  </div>
  <div id="calendar-days"></div>
  <h3 id="calendar-selected"></h3>
  <ul id="calendar-events"></ul>
  <h3>Напоминания</h3>
  <ul id="agenda-reminders"></ul>
  <p id="agenda-status" role="status"></p>
</dialog>
<script>
function enablePortraitGaze() {
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const photo = document.querySelector('.portrait-photo img');
  const canvas = document.querySelector('.portrait-photo canvas');
  const prompt = document.querySelector('#prompt');
  const context = canvas.getContext('2d');
  if (!context) return;

  // Iris centers and eyelid bounds in the original 365 × 547 Putin.png.
  const eyes = [
    {x: 128, y: 211, left: 108, right: 149, top: 203, bottom: 221},
    {x: 231, y: 212, left: 211, right: 250, top: 204, bottom: 222},
  ];
  const innerBrows = [
    {x: 150, y: 195, left: 131, right: 171, top: 183, bottom: 204},
    {x: 210, y: 196, left: 191, right: 230, top: 184, bottom: 205},
  ];
  let pointer = null;
  let frame = null;
  let typing = false;
  let typingTimer;

  function movePatch(region, shiftX, shiftY) {
    const {x, y, left, right, top, bottom} = region;
    const sourceX = [left, x - 6, x + 6, right];
    const sourceY = [top, y - 5, y + 5, bottom];
    const targetX = [left, x - 6 + shiftX, x + 6 + shiftX, right];
    const targetY = [top, y - 5 + shiftY, y + 5 + shiftY, bottom];

    // Stretch pixels around the moving center while anchoring the patch edges.
    context.save();
    context.beginPath();
    context.ellipse((left + right) / 2, (top + bottom) / 2,
      (right - left) / 2, (bottom - top) / 2, 0, 0, Math.PI * 2);
    context.clip();
    for (let row = 0; row < 3; row++) {
      for (let col = 0; col < 3; col++) {
        context.drawImage(photo,
          sourceX[col], sourceY[row], sourceX[col + 1] - sourceX[col], sourceY[row + 1] - sourceY[row],
          targetX[col], targetY[row], targetX[col + 1] - targetX[col], targetY[row + 1] - targetY[row]);
      }
    }
    context.restore();
  }

  function draw() {
    frame = null;
    context.clearRect(0, 0, canvas.width, canvas.height);
    if (motion.matches || !photo.complete || !photo.naturalWidth) return;

    if (typing) {
      movePatch(innerBrows[0], 2, 4);
      movePatch(innerBrows[1], -2, 4);
    }
    if (!pointer) return;
    const rect = photo.getBoundingClientRect();
    for (const eye of eyes) {
      const dx = pointer.x - (rect.left + eye.x * rect.width / canvas.width);
      const dy = pointer.y - (rect.top + eye.y * rect.height / canvas.height);
      const distance = Math.max(55, Math.hypot(dx, dy));
      movePatch(eye, Math.round(dx * 5 / distance), Math.round(dy * 2 / distance));
    }
  }

  function scheduleDraw() {
    if (frame === null) frame = requestAnimationFrame(draw);
  }

  window.addEventListener('pointermove', event => {
    if (event.pointerType !== 'mouse' || motion.matches) return;
    pointer = {x: event.clientX, y: event.clientY};
    scheduleDraw();
  }, {passive: true});

  function reset() {
    pointer = null;
    scheduleDraw();
  }

  function stopFrowning() {
    clearTimeout(typingTimer);
    typing = false;
    scheduleDraw();
  }

  prompt.addEventListener('input', () => {
    clearTimeout(typingTimer);
    typing = prompt.value.length > 0;
    if (typing) typingTimer = setTimeout(stopFrowning, 550);
    scheduleDraw();
  });
  prompt.addEventListener('blur', stopFrowning);
  prompt.form.addEventListener('submit', stopFrowning);

  photo.addEventListener('load', scheduleDraw);
  window.addEventListener('resize', scheduleDraw);
  window.addEventListener('blur', reset);
  document.documentElement.addEventListener('pointerleave', reset);
  motion.addEventListener('change', reset);
}

function paintGzhelBorder() {
  const canvas = document.createElement('canvas');
  canvas.width = 384;
  canvas.height = 96;
  const brush = canvas.getContext('2d');
  if (!brush) return;
  brush.scale(3, 3);
  brush.strokeStyle = '#24569e';
  brush.lineWidth = .65;

  function line(path) { brush.stroke(new Path2D(path)); }
  function stroke(path, top, bottom) {
    const cobalt = brush.createLinearGradient(0, top, 0, bottom);
    cobalt.addColorStop(0, '#dceafa');
    cobalt.addColorStop(.45, '#6f9fd3');
    cobalt.addColorStop(1, '#103c83');
    brush.fillStyle = cobalt;
    brush.fill(new Path2D(path));
  }

  line('M0 2 H128 M0 30 H128');
  for (const x of [0, 16, 32, 48, 64, 80, 96, 112]) {
    line(`M${x} 29 q8 -7 16 0`);
  }
  for (const direction of [-1, 1]) {
    brush.save();
    brush.translate(64, 0);
    brush.scale(direction, 1);
    line('M10 20 C26 26 29 8 49 13 C59 16 51 25 44 21 C40 19 45 16 48 18');
    stroke('M16 21 C18 13 23 8 34 8 C30 15 25 19 16 21 Z', 8, 21);
    stroke('M20 22 C31 19 36 24 40 26 C30 29 24 26 20 22 Z', 20, 28);
    stroke('M33 15 C36 8 42 5 48 6 C45 12 40 14 33 15 Z', 5, 16);
    brush.restore();
  }
  stroke('M48 15 C48 8 57 5 63 11 C67 5 79 7 80 15 C80 23 71 26 64 27 C55 26 48 22 48 15 Z', 7, 26);
  stroke('M51 13 C56 17 61 19 64 24 C59 25 52 20 51 13 Z', 13, 24);
  stroke('M77 13 C73 17 66 20 64 24 C71 24 77 19 77 13 Z', 13, 24);
  stroke('M55 12 C59 8 69 9 73 13 C71 18 62 20 58 16 C62 17 69 15 68 13 C65 11 60 12 55 12 Z', 9, 19);
  document.documentElement.style.setProperty('--gzhel-pattern', `url(${canvas.toDataURL()})`);
}

const form = document.querySelector('form');
const jobs = document.querySelector('#jobs');
const transcript = document.querySelector('#transcript');
const sidebar = document.querySelector('#sidebar');
const toggleChats = document.querySelector('#toggle-chats');
const newChat = document.querySelector('#new-chat');
const submit = form.querySelector('button[type="submit"]');
const chatStatus = document.querySelector('#chat-status');
const chatList = document.querySelector('#chat-list');
const input = document.querySelector('#prompt');
let activeChat = null;
let busy = true;

function showChats(open) {
  sidebar.classList.toggle('open', open);
  toggleChats.setAttribute('aria-expanded', String(open));
}

toggleChats.onclick = () => showChats(!sidebar.classList.contains('open'));
sidebar.addEventListener('keydown', event => {
  if (event.key === 'Escape' && sidebar.classList.contains('open')) {
    showChats(false);
    toggleChats.focus();
  }
});

function scrollToLatest() {
  transcript.scrollTop = transcript.scrollHeight;
}

function setBusy(value) {
  busy = value;
  newChat.disabled = value;
  submit.disabled = value || activeChat === null;
  for (const button of chatList.querySelectorAll('button')) button.disabled = value;
}

async function read(path, options) {
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
const states = {pending: 'В очереди', running: 'В работе', failed: 'Ошибка', done: 'Готово'};
async function refresh() {
  const rows = await read('/usage');
  document.querySelector('#usage').textContent = rows.map(row =>
    row.model + ' · вызовы: ' + row.calls + ' · токены: ' + row.total_tokens
  ).join(' | ') || 'Вызовов пока нет';
}
function showResult(result, output) {
  output.textContent = states[result.status] || '';
  if (result.answer) output.textContent += '\\n' + result.answer;
}

function follow(result, output) {
  const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 48;
  showResult(result, output);
  if (output.isConnected && nearBottom) scrollToLatest();
  if (['pending', 'running'].includes(result.status)) {
    setTimeout(() => poll(result.id, output), 700);
  }
}

async function poll(id, output) {
  if (!output.isConnected) return;
  try {
    const result = await read('/jobs/' + id);
    follow(result, output);
    if (!['pending', 'running'].includes(result.status)) await refresh();
  } catch (error) { output.textContent = error.message; }
}

function message(prompt) {
  const entry = document.createElement('article');
  const heading = document.createElement('h2');
  const output = document.createElement('pre');
  heading.textContent = prompt;
  entry.append(heading, output);
  return {entry, output};
}

function post(path, payload) {
  return read(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
}

async function listChats() {
  const chats = await read('/chats');
  chatList.replaceChildren(...chats.map(chat => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.disabled = busy;
    button.textContent = chat.title?.trim() || 'Чат №' + chat.id;
    if (chat.id === activeChat) button.setAttribute('aria-current', 'true');
    button.onclick = () => act(async () => {
      await openChat(chat.id);
      showChats(false);
      input.focus();
    });
    item.append(button);
    return item;
  }));
  return chats;
}

async function openChat(id) {
  const history = await read('/chats/' + id);
  activeChat = id;
  input.value = '';
  jobs.replaceChildren(...history.reverse().map(result => {
    const {entry, output} = message(result.prompt);
    follow(result, output);
    return entry;
  }));
  scrollToLatest();
  await listChats();
}

async function act(action) {
  if (busy) return;
  setBusy(true);
  chatStatus.textContent = '';
  try { await action(); }
  catch (error) { chatStatus.textContent = error.message; }
  finally { setBusy(false); }
}

newChat.onclick = () => act(async () => {
  const chat = await post('/chats', {});
  await openChat(chat.id);
  showChats(false);
  chatStatus.textContent = 'Создан новый чат №' + chat.id + '.';
  input.focus();
});

form.onsubmit = event => {
  event.preventDefault();
  if (activeChat === null) return;
  act(async () => {
    const prompt = input.value;
    const result = await post('/jobs', {prompt, chat_id: activeChat});
    if (input.value === prompt) input.value = '';
    const {entry, output} = message(prompt);
    jobs.append(entry);
    follow({...result, status: 'pending'}, output);
    scrollToLatest();
    await listChats();
  });
};

async function initialize() {
  setBusy(false);
  await act(async () => {
    const chats = await listChats();
    if (chats.length) await openChat(chats[0].id);
    await refresh();
  });
}
paintGzhelBorder();
enablePortraitGaze();
initialize();
</script>
<script src="/agenda.js"></script>
</body>
</html>"""


def serve(store, run, cwd, port):
    stop = Event()
    agenda = Agenda(store)
    page = PAGE.replace("__PROMPT_LENGTH__", str(MAX_PROMPT_LENGTH))
    images = {
        f"/{name}": Path(__file__).with_name(name).read_bytes()
        for name in ("logo.png", "Putin.png")
    }
    agenda_script = Path(__file__).with_name("agenda.js").read_bytes()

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
            elif self.path in images:
                self.send(200, images[self.path], "image/png")
            elif self.path == "/agenda.js":
                self.send(200, agenda_script, "text/javascript; charset=utf-8")
            elif self.path.startswith("/agenda/"):
                self.get_agenda()
            elif self.path == "/chats":
                self.send(200, store.list_chats())
            elif self.path.startswith("/chats/") and self.path[7:].isascii() and self.path[7:].isdigit() and len(self.path) < 25:
                history = store.chat_jobs(int(self.path[7:]))
                if history is None:
                    self.send(404, {"error": "Чат не найден."})
                else:
                    self.send(200, history)
            elif self.path == "/usage":
                self.send(200, store.usage())
            elif self.path.startswith("/jobs/") and self.path[6:].isascii() and self.path[6:].isdigit() and len(self.path) < 24:
                job = store.get(int(self.path[6:]))
                self.send(200 if job else 404, job or {"error": "Задача не найдена."})
            else:
                self.send(404, {"error": "Страница не найдена."})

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
