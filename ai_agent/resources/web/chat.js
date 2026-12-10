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

const form = document.querySelector('#chat-form');
const jobs = document.querySelector('#jobs');
const transcript = document.querySelector('#transcript');
const sidebar = document.querySelector('#sidebar');
const toggleChats = document.querySelector('#toggle-chats');
const newChat = document.querySelector('#new-chat');
const deleteAll = document.querySelector('#delete-all-chats');
const deleteDialog = document.querySelector('#delete-dialog');
const submit = form.querySelector('button[type="submit"]');
const chatStatus = document.querySelector('#chat-status');
const chatList = document.querySelector('#chat-list');
const input = document.querySelector('#prompt');
const modelPicker = document.querySelector('#chat-model');
const modelChoices = [...modelPicker.querySelectorAll('input[type="radio"]')];
const modelLabels = new Map(modelChoices.map(choice => [choice.value, choice.dataset.label]));
let selectedModel = modelChoices.find(choice => choice.checked);
const drafts = new Map();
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
  newChat.disabled = busy;
  deleteAll.disabled = busy || !chatList.children.length;
  input.disabled = activeChat === null;
  jobs.dataset.emptyText = activeChat === null ? 'Создайте новый чат' : 'Начните диалог';
  submit.disabled = busy || activeChat === null || !input.value.trim();
  for (const button of chatList.querySelectorAll('button')) button.disabled = busy;
}

async function read(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    const error = new Error(result?.error || 'Ошибка HTTP ' + response.status);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

const contextMeter = document.querySelector('#context-meter');
const contextLabel = document.querySelector('#context-label');
const tokenNumber = new Intl.NumberFormat('ru');
const tokenDelta = new Intl.NumberFormat('ru', {signDisplay: 'exceptZero'});
const perfNumber = new Intl.NumberFormat('ru', {maximumFractionDigits: 2});

function contextText(context, window) {
  const used = context ? (context.estimated ? '≈' : '') + tokenNumber.format(context.used) : '—';
  return used + ' / ' + tokenNumber.format(window) + ' токенов';
}

function updateContext() {
  let context;
  let contextModel;
  for (const entry of jobs.children) {
    const next = entry.context;
    const label = entry.querySelector('.message-context');
    const parts = [];
    if (entry.model) parts.push(modelLabels.get(entry.model) ?? entry.model);
    if (next) {
      const previous = contextModel === entry.model && context?.window === next.window ? context : null;
      const before = previous?.used ?? 0;
      const estimated = previous?.estimated || next.estimated;
      const delta = tokenDelta.format(next.used - before);
      parts.push('Контекст ' + (estimated ? '≈' : '') + delta + ' токенов');
      label.title = tokenNumber.format(before) + ' → ' + tokenNumber.format(next.used) + ' токенов';
      context = next;
      contextModel = entry.model;
    }
    if (Number.isFinite(entry.modelSwitchMs)) {
      parts.push('Смена модели ' + perfNumber.format(entry.modelSwitchMs / 1000) + ' с');
    }
    if (Number.isFinite(entry.durationMs)) {
      parts.push('Работа ' + perfNumber.format(entry.durationMs / 1000) + ' с');
    }
    const speed = entry.generationSpeed;
    if (speed) {
      parts.push('Скорость ' + (speed.estimated ? '≈' : '') +
        perfNumber.format(speed.tokens_per_second) + ' токенов/с');
    }
    const text = parts.join(' · ');
    if (label.textContent !== text) label.textContent = text;
  }
  if (selectedModel.value && selectedModel.value !== contextModel) context = undefined;
  contextMeter.max = context?.window ?? Number(selectedModel.dataset.window);
  contextMeter.value = context?.used ?? 0;
  contextLabel.textContent = contextText(context, contextMeter.max);
  contextMeter.setAttribute('aria-valuetext', contextLabel.textContent);
}

modelPicker.style.setProperty('--positions', modelChoices.length);
modelPicker.style.setProperty('--position', modelChoices.indexOf(selectedModel));
modelPicker.addEventListener('change', event => {
  selectedModel = event.target;
  modelPicker.style.setProperty('--position', modelChoices.indexOf(selectedModel));
  updateContext();
});

const jobStates = {pending: 'В очереди', failed: 'Ошибка'};

function jobStatusText(result) {
  if (result.status !== 'running') return jobStates[result.status] || '';
  let status = 'Подготовка';
  let started;
  if (Number.isFinite(result.work_started_at)) {
    status = 'В работе';
    started = result.work_started_at;
  } else if (Number.isFinite(result.model_switch_started_at) && !Number.isFinite(result.model_switch_ms)) {
    status = 'Смена модели';
    started = result.model_switch_started_at;
  }
  if (started === undefined) return status;
  const elapsed = Math.max(0, Math.floor(Date.now() / 1000 - started));
  const minutes = Math.floor(elapsed / 60);
  const secondsLeft = String(elapsed % 60).padStart(2, '0');
  return status + ' · ' + minutes + ':' + secondsLeft;
}
const skillStates = {running: 'В процессе', error: 'Ошибка', ok: 'Успешно'};

function labeledValue(label, value) {
  const block = document.createElement('div');
  const heading = document.createElement('strong');
  const body = document.createElement('pre');
  heading.textContent = label;
  body.textContent = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  block.append(heading, body);
  return block;
}

function renderSkill(call, expanded) {
  const item = document.createElement('li');
  const row = document.createElement('div');
  const name = document.createElement('span');
  const badge = document.createElement('span');
  const toggle = document.createElement('button');
  const payload = document.createElement('div');
  name.className = 'skill-name';
  name.textContent = call.skill;
  row.className = 'skill-row';
  toggle.type = 'button';
  toggle.className = 'skill-toggle';
  badge.className = 'skill-badge';
  badge.dataset.status = call.status;
  badge.textContent = skillStates[call.status];
  payload.className = 'skill-payload';
  payload.append(labeledValue('Запрос · ' + call.tool, call.request ?? 'Детали запроса не сохранены.'));
  if (call.status !== 'running') {
    payload.append(labeledValue(
      call.status === 'error' ? 'Ошибка' : 'Результат', call.result ?? 'Детали результата не сохранены.'
    ));
  }
  row.append(name, badge, toggle);
  item.append(row, payload);

  function setExpanded(open) {
    payload.hidden = !open;
    toggle.textContent = open ? '▾' : '▸';
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', (open ? 'Свернуть детали: ' : 'Раскрыть детали: ') + call.skill);
  }

  setExpanded(expanded);
  toggle.addEventListener('click', () => setExpanded(payload.hidden));
  toggle.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !payload.hidden) {
      event.stopPropagation();
      setExpanded(false);
    }
  });
  return item;
}

function showActivity(entry, result) {
  const calls = result.skill_calls ?? [];
  const list = entry.querySelector('.skill-list');
  const signature = JSON.stringify(calls);
  if (list.signature !== signature) {
    const oldToggles = [...list.querySelectorAll('.skill-toggle')];
    list.replaceChildren(...calls.map((call, index) => renderSkill(
      call, oldToggles[index]?.getAttribute('aria-expanded') === 'true'
    )));
    const paths = new Set(calls.flatMap(call => [call.automatic_guide, call.opened_markdown]).filter(Boolean));
    const files = entry.querySelector('.skill-files');
    files.replaceChildren(...[...paths].map(path => {
      const file = document.createElement('li');
      const code = document.createElement('code');
      code.textContent = path;
      file.append(code);
      return file;
    }));
    files.parentElement.hidden = !paths.size;
    list.signature = signature;
    list.parentElement.hidden = !calls.length;
  }
}

function showResult(result, output) {
  const status = document.createElement('pre');
  status.className = 'message-status';
  status.dataset.status = result.status;
  status.textContent = jobStatusText(result);
  output.replaceChildren(status);
  if (result.answer_html) {
    const answer = document.createElement('div');
    answer.className = 'markdown';
    answer.innerHTML = result.answer_html;
    output.append(answer);
  } else if (result.answer) {
    status.textContent += (status.textContent ? '\n' : '') + result.answer;
  }
  const entry = output.parentElement;
  entry.model = result.model;
  entry.context = result.context;
  entry.modelSwitchMs = result.model_switch_ms;
  entry.durationMs = result.duration_ms;
  entry.generationSpeed = result.generation_speed;
  showActivity(entry, result);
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
  let result;
  try {
    result = await read('/jobs/' + id);
  } catch (error) {
    if (!output.isConnected) return;
    if (!error.status || error.status >= 500) {
      output.textContent = 'Связь прервалась. Проверяем статус запроса…';
      setTimeout(() => poll(id, output), 2000);
    } else {
      output.textContent = error.message;
    }
    return;
  }
  if (output.isConnected) follow(result, output);
}

function message(prompt) {
  const entry = document.createElement('article');
  const heading = document.createElement('h2');
  const output = document.createElement('div');
  const context = document.createElement('p');
  const skillSection = document.createElement('div');
  const skillLabel = document.createElement('p');
  const skills = document.createElement('ul');
  heading.textContent = prompt;
  output.className = 'message-output';
  context.className = 'message-context';
  skillSection.className = 'skill-section';
  skillSection.hidden = true;
  skillLabel.className = 'skill-label';
  skillLabel.textContent = 'Навыки:';
  skills.className = 'skill-list';
  const fileSection = document.createElement('div');
  const fileLabel = document.createElement('p');
  const files = document.createElement('ul');
  fileSection.className = 'skill-files-section';
  fileSection.hidden = true;
  fileLabel.className = 'skill-label';
  fileLabel.textContent = 'Материалы:';
  files.className = 'skill-files';
  fileSection.append(fileLabel, files);
  skillSection.append(skillLabel, skills, fileSection);
  entry.append(heading, output, context, skillSection);
  return {entry, output};
}

function post(path, payload) {
  return read(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
}

function renderChats(chats) {
  chatList.replaceChildren(...chats.map(chat => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    const remove = document.createElement('button');
    const title = chat.title?.trim() || 'Чат №' + chat.id;
    button.type = remove.type = 'button';
    button.disabled = remove.disabled = busy;
    button.className = 'chat-link';
    button.textContent = title;
    button.title = title;
    if (chat.id === activeChat) button.setAttribute('aria-current', 'true');
    button.onclick = () => act(async () => {
      await openChat(chat.id, chats);
      showChats(false);
      input.focus();
    });
    remove.className = 'chat-delete';
    const icon = document.createElement('span');
    icon.className = 'trash-icon';
    icon.setAttribute('aria-hidden', 'true');
    remove.append(icon);
    remove.setAttribute('aria-label', 'Удалить чат «' + title + '»');
    remove.title = 'Удалить чат';
    remove.onclick = () => confirmDelete(chat.id, title);
    item.append(button, remove);
    return item;
  }));
}

function resizeInput() {
  input.style.height = 'auto';
  input.style.height = input.scrollHeight + input.offsetHeight - input.clientHeight + 'px';
}

function setInput(value) {
  input.value = value;
  resizeInput();
}

async function openChat(id, chats) {
  const history = await read('/chats/' + id);
  if (activeChat !== null) drafts.set(activeChat, input.value);
  activeChat = id;
  setInput(drafts.get(id) || '');
  jobs.replaceChildren(...history.reverse().map(result => {
    const {entry, output} = message(result.prompt);
    follow(result, output);
    return entry;
  }));
  updateContext();
  scrollToLatest();
  renderChats(chats ?? await read('/chats'));
}

async function act(action) {
  if (busy) return;
  setBusy(true);
  chatStatus.textContent = '';
  try { await action(); }
  catch (error) { chatStatus.textContent = error.message; }
  finally { setBusy(false); }
}

function confirmDelete(id, title) {
  const all = id === null;
  deleteDialog.querySelector('#delete-title').textContent = all ? 'Удалить все чаты?' : 'Удалить чат?';
  deleteDialog.querySelector('#delete-description').textContent = all
    ? 'История всех чатов в этой рабочей области будет удалена.'
    : 'История чата «' + title + '» будет удалена.';
  deleteDialog.returnValue = '';
  deleteDialog.addEventListener('close', () => {
    if (deleteDialog.returnValue !== 'delete') return;
    act(async () => {
      await read(all ? '/chats' : '/chats/' + id, {method: 'DELETE'});
      if (all) drafts.clear();
      else drafts.delete(id);
      const chats = await read('/chats');
      if (all || activeChat === id) {
        activeChat = null;
        setInput('');
        jobs.replaceChildren();
        if (chats.length) {
          await openChat(chats[0].id, chats);
          return;
        }
        updateContext();
      }
      renderChats(chats);
    }).then(() => {
      if (!chatList.children.length) newChat.focus();
    });
  }, {once: true});
  deleteDialog.showModal();
}

deleteAll.onclick = () => confirmDelete(null);

newChat.onclick = () => act(async () => {
  const chat = await post('/chats', {});
  await openChat(chat.id);
  showChats(false);
  input.focus();
});

input.addEventListener('input', () => {
  resizeInput();
  submit.disabled = busy || activeChat === null || !input.value.trim();
});
input.addEventListener('keydown', event => {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  if (!submit.disabled) form.requestSubmit();
});
window.addEventListener('resize', resizeInput);

form.onsubmit = event => {
  event.preventDefault();
  if (activeChat === null || !input.value.trim()) return;
  act(async () => {
    const prompt = input.value;
    const model = selectedModel.value || null;
    const result = await post('/jobs', {prompt, chat_id: activeChat, model});
    if (input.value === prompt) setInput('');
    const {entry, output} = message(prompt);
    jobs.append(entry);
    follow({...result, model, status: 'pending'}, output);
    scrollToLatest();
    renderChats(await read('/chats'));
  });
};

async function initialize() {
  setBusy(false);
  await act(async () => {
    const chats = await read('/chats');
    if (chats.length) await openChat(chats[0].id, chats);
    else updateContext();
  });
}
enablePortraitGaze();
initialize();
