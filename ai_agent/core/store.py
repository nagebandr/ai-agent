"""Shared task queue, conversation state and local vector retrieval."""

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from math import sqrt
from pathlib import Path
from time import time
from uuid import uuid4

MAX_PROMPT_LENGTH = 16000


def vector(text: str) -> dict[str, float]:
    counts = Counter(
        hashlib.blake2s(word.encode(), digest_size=4).hexdigest()
        for word in re.findall(r"\w+", text.casefold())
    )
    norm = sqrt(sum(value * value for value in counts.values()))
    return {key: count / norm for key, count in counts.items()}


def similarity(query, document):
    return sum(value * document.get(key, 0) for key, value in query.items())


def excerpt(text, query):
    passages = (text[start : start + 500] for start in range(0, len(text), 375))
    return max(passages, key=lambda passage: similarity(query, vector(passage)), default="")


class Store:
    def __init__(self, root: Path):
        state_home = Path(os.environ.get("AI_AGENT_STATE_DIR", Path.home() / ".ai-agent"))
        workspace_id = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()[:24]
        self.directory = state_home.resolve() / workspace_id
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.directory / "state.sqlite"
        self.worker = self.directory / "worker.sqlite"
        with closing(self.open()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY, cwd TEXT NOT NULL, prompt TEXT NOT NULL,
                    source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    answer TEXT, trace TEXT NOT NULL, started_at REAL, model TEXT
                );
                CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY, deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS job_sequence (
                    id INTEGER PRIMARY KEY CHECK (id = 1), last_job INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS state (
                    id INTEGER PRIMARY KEY, history TEXT NOT NULL, summary TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory (
                    job INTEGER PRIMARY KEY, text TEXT NOT NULL, vector TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, trace TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS skill_calls (
                    id INTEGER PRIMARY KEY, trace TEXT NOT NULL, call_id TEXT NOT NULL, data TEXT NOT NULL,
                    UNIQUE (trace, call_id)
                );
                CREATE TABLE IF NOT EXISTS telegram_updates (
                    stream TEXT NOT NULL, update_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL, job INTEGER REFERENCES jobs(id), reply TEXT,
                    sent_chars INTEGER NOT NULL DEFAULT 0, delivered INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (stream, update_id)
                );
                CREATE INDEX IF NOT EXISTS telegram_pending ON telegram_updates (stream, update_id)
                    WHERE delivered = 0;
                CREATE TABLE IF NOT EXISTS calendar_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                    starts_at TEXT NOT NULL, ends_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS calendar_start ON calendar_entries (starts_at, id);
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,
                    due_at TEXT NOT NULL, closed TEXT CHECK (closed IN ('read', 'cancelled'))
                );
                CREATE INDEX IF NOT EXISTS reminders_due ON reminders (due_at, id)
                    WHERE closed IS NULL;
            """)
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT OR IGNORE INTO job_sequence (id, last_job)
                SELECT 1, coalesce(max(id), 0) FROM jobs
            """)
            # Existing conversations belong to the first chat.
            db.execute("INSERT OR IGNORE INTO chats (id) VALUES (1)")
            if "deleted" not in {column["name"] for column in db.execute("PRAGMA table_info(chats)")}:
                db.execute("ALTER TABLE chats ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
            for table in ("jobs", "memory"):
                columns = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
                if "chat_id" not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN chat_id INTEGER NOT NULL DEFAULT 1")
            job_columns = {column["name"] for column in db.execute("PRAGMA table_info(jobs)")}
            if "started_at" not in job_columns:
                db.execute("ALTER TABLE jobs ADD COLUMN started_at REAL")
            if "model" not in job_columns:
                db.execute("ALTER TABLE jobs ADD COLUMN model TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS memory_chat ON memory (chat_id)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_chat ON jobs (chat_id)")
            db.execute("CREATE INDEX IF NOT EXISTS events_trace ON events (trace)")

    def open(self, path=None):
        db = sqlite3.connect(path or self.db, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def new_chat(self) -> int:
        with closing(self.open()) as db, db:
            return db.execute("INSERT INTO chats DEFAULT VALUES").lastrowid

    def has_chat(self, chat_id: int) -> bool:
        with closing(self.open()) as db:
            return db.execute("SELECT 1 FROM chats WHERE id = ? AND deleted = 0", (chat_id,)).fetchone() is not None

    def list_chats(self):
        with closing(self.open()) as db:
            return [dict(row) for row in db.execute("""
                SELECT chats.id, (
                    SELECT substr(prompt, 1, 80) FROM jobs
                    WHERE chat_id = chats.id ORDER BY id LIMIT 1
                ) AS title
                FROM chats WHERE deleted = 0 ORDER BY chats.id DESC
            """)]

    def delete_chats(self, chat_id: int | None = None) -> int:
        with closing(self.open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TEMP TABLE selected_chats AS
                SELECT id FROM chats WHERE deleted = 0 AND (? IS NULL OR id = ?)
            """, (chat_id, chat_id))
            if db.execute("""
                SELECT 1 FROM jobs WHERE chat_id IN (SELECT id FROM selected_chats)
                AND status IN ('pending', 'running') LIMIT 1
            """).fetchone():
                raise ValueError("Дождитесь завершения запросов в этих чатах.")
            db.execute("""
                UPDATE telegram_updates SET job = NULL, reply = NULL, delivered = 1
                WHERE job IN (SELECT id FROM jobs WHERE chat_id IN (SELECT id FROM selected_chats))
            """)
            db.execute("""
                DELETE FROM skill_calls WHERE trace IN (
                    SELECT trace FROM jobs WHERE chat_id IN (SELECT id FROM selected_chats)
                )
            """)
            db.execute("DELETE FROM memory WHERE chat_id IN (SELECT id FROM selected_chats)")
            db.execute("DELETE FROM state WHERE id IN (SELECT id FROM selected_chats)")
            db.execute("DELETE FROM jobs WHERE chat_id IN (SELECT id FROM selected_chats)")
            return db.execute("UPDATE chats SET deleted = 1 WHERE id IN (SELECT id FROM selected_chats)").rowcount

    def chat_jobs(self, chat_id: int, *, activity=False):
        with closing(self.open()) as db:
            if not db.execute("SELECT 1 FROM chats WHERE id = ? AND deleted = 0", (chat_id,)).fetchone():
                return None
            rows = [dict(row) for row in db.execute("""
                SELECT id, prompt, status, answer, started_at, model FROM jobs
                WHERE chat_id = ? ORDER BY id DESC
            """, (chat_id,))]
            if activity:
                self.add_activity(db, rows)
            return rows

    def submit(self, cwd, prompt: str, source: str, chat_id: int | None = None, *, model: str | None = None) -> int:
        with closing(self.open()) as db, db:
            return self._submit(db, cwd, prompt, source, chat_id, model=model)

    @staticmethod
    def _submit(db, cwd, prompt, source, chat_id, *, model=None):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_LENGTH:
            raise ValueError(f"Введите сообщение длиной от 1 до {MAX_PROMPT_LENGTH} символов.")
        if chat_id is None:
            db.execute("INSERT INTO chats (deleted) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM chats WHERE deleted = 0)")
        next_id = db.execute(
            "UPDATE job_sequence SET last_job = last_job + 1 WHERE id = 1 RETURNING last_job"
        ).fetchone()[0]
        job = db.execute(
            """
            INSERT INTO jobs (id, cwd, prompt, source, trace, model, chat_id)
            SELECT ?, ?, ?, ?, ?, ?, id FROM chats
            WHERE deleted = 0 AND id = coalesce(?, (SELECT max(id) FROM chats WHERE deleted = 0))
            """,
            (next_id, cwd, prompt, source, uuid4().hex, model, chat_id),
        )
        if not job.rowcount:
            raise ValueError("Чат не найден.")
        return job.lastrowid

    def accept_telegram(self, stream, update_id, message_id, cwd, chat_id, *, prompt=None, reply=None):
        with closing(self.open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM telegram_updates WHERE stream = ? AND update_id = ?",
                (stream, update_id),
            ).fetchone():
                return
            job = None
            if prompt is not None:
                try:
                    job = self._submit(db, cwd, prompt, "telegram", chat_id)
                except ValueError as exc:
                    reply = str(exc)
            db.execute(
                """
                INSERT INTO telegram_updates (stream, update_id, message_id, job, reply)
                VALUES (?, ?, ?, ?, ?)
                """,
                (stream, update_id, message_id, job, reply),
            )

    def telegram_pending(self, stream):
        with closing(self.open()) as db:
            row = db.execute(
                """
                SELECT updates.update_id, updates.message_id, updates.reply, updates.sent_chars,
                       jobs.chat_id, jobs.status, jobs.answer
                FROM telegram_updates AS updates LEFT JOIN jobs ON updates.job = jobs.id
                WHERE updates.stream = ? AND updates.delivered = 0
                  AND (updates.job IS NULL OR jobs.status IN ('done', 'failed'))
                ORDER BY updates.update_id LIMIT 1
                """,
                (stream,),
            ).fetchone()
            return dict(row) if row else None

    def telegram_sent(self, stream, update_id, sent_chars, done):
        with closing(self.open()) as db, db:
            db.execute(
                """
                UPDATE telegram_updates SET sent_chars = ?, delivered = ?
                WHERE stream = ? AND update_id = ?
                """,
                (sent_chars, done, stream, update_id),
            )

    def get(self, job: int, *, activity=False):
        with closing(self.open()) as db:
            row = db.execute(
                "SELECT id, status, answer, started_at, model FROM jobs WHERE id = ?", (job,)
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            if activity:
                self.add_activity(db, [result])
            return result

    def record_skill_call(self, trace, call_id, details):
        with closing(self.open()) as db, db:
            db.execute("""
                INSERT INTO skill_calls (trace, call_id, data) VALUES (?, ?, ?)
                ON CONFLICT (trace, call_id) DO UPDATE SET data = excluded.data
            """, (trace, call_id, json.dumps(details, ensure_ascii=False)))

    @staticmethod
    def add_activity(db, rows):
        by_id = {row["id"]: row for row in rows}
        selected = (json.dumps(list(by_id)),)
        legacy = {}
        for row in db.execute("""
            SELECT jobs.id, events.data FROM json_each(?) AS selected
            JOIN jobs ON jobs.id = selected.value
            JOIN events ON events.trace = jobs.trace
            ORDER BY events.id
        """, selected):
            job = by_id[row["id"]]
            event = json.loads(row["data"])
            if event.get("kind") == "llm":
                if not job["model"] and event.get("model") and not event.get("compaction"):
                    job["model"] = event["model"]
                usage = event.get("usage", {})
                if type(usage.get("total_tokens")) is not int:
                    continue
                if event.get("window") and not event.get("compaction"):
                    job["context"] = {
                        "window": event["window"],
                        "used": usage["total_tokens"],
                        "estimated": bool(usage.get("estimated")),
                    }
                    job.pop("generation_speed", None)
                    speed = usage.get("generation_tps")
                    generated = usage.get("completion_tokens")
                    duration = event.get("duration_ms")
                    if type(speed) in (int, float) and 0 < speed < float("inf"):
                        job["generation_speed"] = {"tokens_per_second": speed, "estimated": False}
                    elif type(generated) is int and generated > 0 and type(duration) is int and duration > 0:
                        job["generation_speed"] = {
                            "tokens_per_second": generated * 1000 / duration, "estimated": True,
                        }
            elif event.get("kind") in {"model_switch_started", "work_started"}:
                job[event["kind"] + "_at"] = event["time"]
            elif event.get("kind") == "model_switch":
                job["model_switch_ms"] = event["duration_ms"]
            elif event.get("kind") == "task" and event.get("work_started", True):
                duration = event.get("duration_ms")
                if type(duration) is int and duration >= 0:
                    job["duration_ms"] = duration
            elif event.get("kind") == "tool" and event.get("skill"):
                diagnostics = event.get("jra") or event.get("search") or {}
                legacy.setdefault(row["id"], []).append({
                    "skill": event["skill"],
                    "tool": event["tool"],
                    "status": "error" if event.get("error") else "ok",
                    "request": diagnostics.get("filters", diagnostics.get("parameters")),
                    "result": diagnostics or event.get("error_detail") or event.get("error"),
                })
        for row in db.execute("""
            SELECT jobs.id, skill_calls.data FROM json_each(?) AS selected
            JOIN jobs ON jobs.id = selected.value
            JOIN skill_calls ON skill_calls.trace = jobs.trace
            ORDER BY skill_calls.id
        """, selected):
            job = by_id[row["id"]]
            call = json.loads(row["data"])
            if call["status"] == "running" and job["status"] == "failed":
                call.update(status="error", result={"error": "Выполнение было прервано."})
            job.setdefault("skill_calls", []).append(call)
        for job_id, calls in legacy.items():
            by_id[job_id].setdefault("skill_calls", calls)

    def conversation(self, prompt: str, chat_id: int):
        query = vector(prompt)
        with closing(self.open()) as db:
            state = db.execute(
                "SELECT history, summary FROM state WHERE id = ?", (chat_id,)
            ).fetchone()
            history = json.loads(state["history"]) if state else []
            candidates = []
            if query:
                # The last completed exchanges are already represented in short-term history.
                for row in db.execute(
                    """
                    SELECT job, text, vector FROM memory WHERE chat_id = ?
                    ORDER BY job DESC LIMIT -1 OFFSET ?
                    """,
                    (chat_id, len(history) // 2),
                ):
                    score = similarity(query, json.loads(row["vector"]))
                    if score:
                        candidates.append((score, row["job"], row["text"]))
        memory = "\n\n".join(
            excerpt(item[2], query) for item in sorted(candidates, reverse=True)[:3]
        )
        return (
            history, memory,
            state["summary"] if state else "",
        )

    def record(self, trace: str, event: dict):
        with closing(self.open()) as db, db:
            db.execute("INSERT INTO events (trace, data) VALUES (?, ?)", (trace, json.dumps(event)))
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"trace_id": trace, **event}, ensure_ascii=False) + "\n")

    def usage(self):
        with closing(self.open()) as db:
            return [dict(row) for row in db.execute("""
                SELECT json_extract(data, '$.model') AS model,
                       count(*) AS calls,
                       sum(coalesce(json_extract(data, '$.usage.prompt_tokens'), 0)) AS prompt_tokens,
                       sum(coalesce(json_extract(data, '$.usage.completion_tokens'), 0)) AS completion_tokens,
                       sum(coalesce(json_extract(data, '$.usage.total_tokens'), 0)) AS total_tokens
                FROM events WHERE json_extract(data, '$.kind') = 'llm'
                  AND json_extract(data, '$.error') IS NULL
                GROUP BY model
            """)]

    def drain(self, run, until=None):
        # A separate SQLite write lock serializes workers without blocking submissions.
        with closing(self.open(self.worker)) as lock:
            lock.execute("PRAGMA busy_timeout = 100")
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    return
                raise
            with closing(self.open()) as db:
                with db:
                    db.execute(
                        "UPDATE jobs SET status = 'failed', answer = ? WHERE status = 'running'",
                        ("Выполнение было прервано.",),
                    )
                while True:
                    row = db.execute(
                        "SELECT * FROM jobs WHERE status = 'pending' ORDER BY id LIMIT 1"
                    ).fetchone()
                    if row is None or (until is not None and row["id"] > until):
                        return
                    job = row["id"]
                    chat_id = row["chat_id"]
                    with db:
                        db.execute("UPDATE jobs SET status = 'running', started_at = ? WHERE id = ?", (time(), job))
                    try:
                        history, memory, summary = self.conversation(row["prompt"], chat_id)
                        answer, history, summary = run(row, history, memory, summary)
                    except Exception as exc:
                        with db:
                            db.execute(
                                "UPDATE jobs SET status = 'failed', answer = ? WHERE id = ?",
                                (str(exc), job),
                            )
                        continue
                    history += [
                        {"role": "user", "content": row["prompt"]},
                        {"role": "assistant", "content": answer},
                    ]
                    document = row["prompt"] + "\n" + answer
                    with db:
                        db.execute("UPDATE jobs SET status = 'done', answer = ? WHERE id = ?", (answer, job))
                        db.execute(
                            "INSERT OR REPLACE INTO state (id, history, summary) VALUES (?, ?, ?)",
                            (chat_id, json.dumps(history), summary),
                        )
                        db.execute(
                            "INSERT INTO memory (job, text, vector, chat_id) VALUES (?, ?, ?, ?)",
                            (job, document, json.dumps(vector(document)), chat_id),
                        )
