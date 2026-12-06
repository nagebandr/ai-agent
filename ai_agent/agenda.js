(() => {
  const dialog = document.querySelector('#agenda-dialog');
  const openButton = document.querySelector('#open-agenda');
  const alertButton = document.querySelector('#reminder-alert');
  const monthTitle = document.querySelector('#calendar-month');
  const days = document.querySelector('#calendar-days');
  const selectedTitle = document.querySelector('#calendar-selected');
  const eventList = document.querySelector('#calendar-events');
  const reminderList = document.querySelector('#agenda-reminders');
  const status = document.querySelector('#agenda-status');
  const monthFormat = new Intl.DateTimeFormat('ru', {month: 'long', year: 'numeric'});
  const dayFormat = new Intl.DateTimeFormat('ru', {day: 'numeric', month: 'long'});
  const timeFormat = new Intl.DateTimeFormat('ru', {dateStyle: 'short', timeStyle: 'short'});
  let selected = new Date();
  let month = new Date(selected.getFullYear(), selected.getMonth(), 1);
  let entries = [];
  let calendarRequest = 0;
  let reminderRequest = 0;
  let remindersKey = '';

  function item(text) {
    const row = document.createElement('li');
    row.textContent = text;
    return row;
  }

  function occursOn(event, date) {
    const endOfDay = new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1);
    return Date.parse(event.starts_at) < endOfDay.getTime() && Date.parse(event.ends_at) > date.getTime();
  }

  function renderCalendar() {
    const year = month.getFullYear();
    const monthIndex = month.getMonth();
    monthTitle.textContent = monthFormat.format(month);
    const cells = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map(name => {
      const cell = document.createElement('span');
      cell.textContent = name;
      return cell;
    });
    const leading = (month.getDay() + 6) % 7;
    for (let i = 0; i < leading; i++) cells.push(document.createElement('span'));
    const count = new Date(year, monthIndex + 1, 0).getDate();
    for (let number = 1; number <= count; number++) {
      const date = new Date(year, monthIndex, number);
      const active = date.toDateString() === selected.toDateString();
      const total = entries.filter(event => occursOn(event, date)).length;
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = number;
      button.setAttribute('aria-label', dayFormat.format(date) + (total ? ' · событий: ' + total : ''));
      button.setAttribute('aria-pressed', String(active));
      button.classList.toggle('has-events', total > 0);
      button.onclick = () => {
        selected = date;
        renderCalendar();
        days.querySelector('[aria-pressed="true"]')?.focus();
      };
      cells.push(button);
    }
    days.replaceChildren(...cells);
    selectedTitle.textContent = dayFormat.format(selected);
    const events = entries.filter(event => occursOn(event, selected));
    eventList.replaceChildren(...(events.length ? events.map(event => item(
      timeFormat.format(new Date(event.starts_at)) + ' — ' +
      timeFormat.format(new Date(event.ends_at)) + ' · ' + event.title
    )) : [item('Событий нет')]));
  }

  async function loadCalendar() {
    const request = ++calendarRequest;
    const end = new Date(month.getFullYear(), month.getMonth() + 1, 1);
    const query = new URLSearchParams({start: month.toISOString(), end: end.toISOString()});
    const rows = [];
    let offset = 0;
    do {
      query.set('offset', offset);
      const data = await read('/agenda/calendar?' + query);
      if (request !== calendarRequest) return;
      rows.push(...data.items);
      offset = data.next_offset;
    } while (offset !== null);
    entries = rows;
    renderCalendar();
  }

  async function refreshReminders() {
    const request = ++reminderRequest;
    const open = dialog.open;
    const data = await read(open ? '/agenda/reminders' : '/agenda/reminders?due=1');
    if (request !== reminderRequest) return;
    const due = data.items.find(entry => entry.status === 'due');
    const alert = due ? 'Напоминание · ' + due.text : '';
    if (alertButton.textContent !== alert) alertButton.textContent = alert;
    alertButton.hidden = !due;
    if (!open || !dialog.open) return;
    const key = JSON.stringify(data);
    if (key === remindersKey) return;
    remindersKey = key;
    const rows = data.items.map(entry => {
      const row = item(timeFormat.format(new Date(entry.due_at)) + ' · ' + entry.text);
      if (entry.status === 'due') {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Прочитано';
        button.onclick = async () => {
          button.disabled = true;
          try {
            await post('/agenda/reminders/read', {id: entry.id});
            await refreshReminders();
          } catch (error) {
            status.textContent = error.message;
            button.disabled = false;
          }
        };
        row.append(button);
      }
      return row;
    });
    if (!rows.length) rows.push(item('Активных напоминаний нет'));
    if (data.next_offset !== null) rows.push(item('Остальные можно посмотреть через чат.'));
    reminderList.replaceChildren(...rows);
  }

  function showError(error) {
    if (dialog.open) status.textContent = error.message;
  }

  function openAgenda() {
    dialog.showModal();
    status.textContent = '';
    loadCalendar().catch(showError);
    refreshReminders().catch(showError);
  }

  function changeMonth(delta) {
    month = new Date(month.getFullYear(), month.getMonth() + delta, 1);
    selected = month;
    entries = [];
    renderCalendar();
    loadCalendar().catch(showError);
  }

  openButton.onclick = openAgenda;
  alertButton.onclick = openAgenda;
  document.querySelector('#close-agenda').onclick = () => dialog.close();
  document.querySelector('#prev-month').onclick = () => changeMonth(-1);
  document.querySelector('#next-month').onclick = () => changeMonth(1);

  async function pollReminders() {
    try { await refreshReminders(); }
    catch (error) { showError(error); }
    finally { setTimeout(pollReminders, 2000); }
  }
  renderCalendar();
  pollReminders();
})();
