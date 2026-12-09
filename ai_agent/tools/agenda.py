"""Calendar entries and persistent, time-based reminders for one workspace."""

from contextlib import closing
from datetime import UTC, datetime, timedelta

TOOL_PAGE_SIZE = 8
WEB_PAGE_SIZE = 200


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Укажите дату и время в ISO 8601 с часовым поясом.")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(UTC).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        pass
    raise ValueError("Укажите дату и время в ISO 8601 с часовым поясом.")


def _text(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200:
        raise ValueError("Введите текст длиной от 1 до 200 символов.")
    return value.strip()


def _offset(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("Укажите неотрицательное смещение.")
    return value


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Укажите положительный ID записи.")
    return value


def _page(rows, offset, limit):
    return {
        "items": [dict(row) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def _event(title, starts_at, ends_at):
    title = _text(title)
    start, end = _timestamp(starts_at), _timestamp(ends_at)
    if end <= start:
        raise ValueError("Окончание события должно быть позже начала.")
    return {"title": title, "starts_at": start, "ends_at": end}


class Agenda:
    def __init__(self, store):
        self.store = store

    def calendar_create(self, title, starts_at, ends_at):
        event = _event(title, starts_at, ends_at)
        with closing(self.store.open()) as db, db:
            entry = db.execute(
                "INSERT INTO calendar_entries (title, starts_at, ends_at) VALUES (:title, :starts_at, :ends_at)",
                event,
            ).lastrowid
        return {"id": entry, **event}

    def calendar_update(self, id, title=None, starts_at=None, ends_at=None):
        entry_id = _id(id)
        if title is None and starts_at is None and ends_at is None:
            raise ValueError("Укажите хотя бы одно изменение события.")
        with closing(self.store.open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT title, starts_at, ends_at FROM calendar_entries WHERE id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Событие не найдено.")
            updated = _event(
                row["title"] if title is None else title,
                row["starts_at"] if starts_at is None else starts_at,
                row["ends_at"] if ends_at is None else ends_at,
            )
            result = {"id": entry_id, **updated}
            db.execute("""
                UPDATE calendar_entries SET title = :title, starts_at = :starts_at, ends_at = :ends_at
                WHERE id = :id
            """, result)
        return result

    def calendar_list(self, start=None, end=None, offset=0, *, web=False):
        now = datetime.now().astimezone()
        start = _timestamp(start if start is not None else now.isoformat())
        if end is None:
            try:
                end = (datetime.fromisoformat(start) + timedelta(days=30)).isoformat()
            except OverflowError:
                raise ValueError("Укажите конец периода явно.") from None
        end = _timestamp(end)
        if end <= start:
            raise ValueError("Конец периода должен быть позже начала.")
        limit = WEB_PAGE_SIZE if web else TOOL_PAGE_SIZE
        offset = _offset(offset)
        with closing(self.store.open()) as db:
            rows = db.execute("""
                SELECT id, title, starts_at, ends_at FROM calendar_entries
                WHERE starts_at < ? AND ends_at > ?
                ORDER BY starts_at, id LIMIT ? OFFSET ?
            """, (end, start, limit + 1, offset)).fetchall()
        return {"now": now.isoformat(timespec="seconds"), **_page(rows, offset, limit)}

    def calendar_delete(self, id):
        with closing(self.store.open()) as db, db:
            removed = db.execute("DELETE FROM calendar_entries WHERE id = ?", (_id(id),)).rowcount
        if not removed:
            raise ValueError("Событие не найдено.")
        return {"id": id, "status": "deleted"}

    def reminder_create(self, text, at=None, in_seconds=None):
        text = _text(text)
        now = datetime.now(UTC)
        if (at is None) == (in_seconds is None):
            raise ValueError("Укажите либо точное время at, либо задержку in_seconds.")
        if in_seconds is not None:
            if type(in_seconds) is not int or not 1 <= in_seconds <= 31_536_000:
                raise ValueError("Задержка должна быть от 1 секунды до 365 дней.")
            at = (now + timedelta(seconds=in_seconds, microseconds=999_999)).isoformat()
        due = _timestamp(at)
        if datetime.fromisoformat(due) <= now:
            raise ValueError("Время напоминания должно быть в будущем.")
        with closing(self.store.open()) as db, db:
            entry = db.execute(
                "INSERT INTO reminders (text, due_at) VALUES (?, ?)", (text, due)
            ).lastrowid
        return {"id": entry, "text": text, "due_at": due, "status": "scheduled"}

    def reminder_list(self, offset=0, *, due_only=False):
        now = datetime.now(UTC).isoformat(timespec="seconds")
        offset = _offset(offset)
        with closing(self.store.open()) as db:
            rows = db.execute("""
                SELECT id, text, due_at, CASE WHEN due_at <= ? THEN 'due' ELSE 'scheduled' END AS status
                FROM reminders WHERE closed IS NULL AND (? = 0 OR due_at <= ?)
                ORDER BY due_at, id LIMIT ? OFFSET ?
            """, (now, due_only, now, TOOL_PAGE_SIZE + 1, offset)).fetchall()
        return _page(rows, offset, TOOL_PAGE_SIZE)

    def reminder_cancel(self, id):
        with closing(self.store.open()) as db, db:
            removed = db.execute("""
                UPDATE reminders SET closed = 'cancelled'
                WHERE id = ? AND closed IS NULL
            """, (_id(id),)).rowcount
        if not removed:
            raise ValueError("Активное напоминание не найдено.")
        return {"id": id, "status": "cancelled"}

    def reminder_read(self, id):
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with closing(self.store.open()) as db, db:
            updated = db.execute("""
                UPDATE reminders SET closed = 'read'
                WHERE id = ? AND due_at <= ? AND (closed IS NULL OR closed = 'read')
            """, (_id(id), now)).rowcount
        if not updated:
            raise ValueError("Наступившее напоминание не найдено.")
        return {"id": id, "status": "read"}
