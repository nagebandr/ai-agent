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
const contextUsage = document.querySelector('#context-usage');
const contextMeter = document.querySelector('#context-meter');
const contextLabel = document.querySelector('#context-label');
const tokenNumber = new Intl.NumberFormat('ru');

function contextText(context) {
  return 'Контекст последнего запроса · ' + (context.estimated ? '≈' : '') +
    tokenNumber.format(context.used) + ' / ' + tokenNumber.format(context.window) + ' токенов';
}

function updateContext() {
  const last = [...jobs.children].reverse().find(entry => entry.context);
  contextMeter.hidden = !last;
  if (last) {
    const context = last.context;
    contextMeter.max = context.window;
    contextMeter.value = context.used;
    contextLabel.textContent = contextText(context);
  } else {
    contextLabel.textContent = 'Окно контекста · ' +
      tokenNumber.format(Number(contextUsage.dataset.window)) + ' токенов · расход пока неизвестен';
  }
}

const states = {pending: 'В очереди', running: 'В работе', failed: 'Ошибка', done: 'Готово'};
async function refresh() {
  const rows = await read('/usage');
  document.querySelector('#usage').textContent = rows.map(row =>
    row.model + ' · вызовы: ' + row.calls + ' · токены: ' + row.total_tokens
  ).join(' | ') || 'Вызовов пока нет';
}
function showResult(result, output) {
  const status = document.createElement('pre');
  status.className = 'message-status';
  status.textContent = states[result.status] || '';
  output.replaceChildren(status);
  if (result.answer_html) {
    const answer = document.createElement('div');
    answer.className = 'markdown';
    answer.innerHTML = result.answer_html;
    output.append(answer);
  } else if (result.answer) {
    status.textContent += '\n' + result.answer;
  }
  const entry = output.parentElement;
  entry.context = result.context;
  const details = [];
  if (result.context) details.push(contextText(result.context));
  if (result.skills?.length) details.push('Навыки · ' + result.skills.join(', '));
  if (result.failed_skills?.length) details.push('Ошибка навыка · ' + result.failed_skills.join(', '));
  entry.querySelector('.activity').textContent = details.join(' · ');
}

function follow(result, output) {
  const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 48;
  showResult(result, output);
  if (output.isConnected) {
    updateContext();
    if (nearBottom) scrollToLatest();
  }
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
  const output = document.createElement('div');
  output.className = 'message-output';
  heading.textContent = prompt;
  const activity = document.createElement('div');
  activity.className = 'activity';
  entry.append(heading, output, activity);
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
  updateContext();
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
