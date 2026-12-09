"""Native tool definitions and workspace operations."""

import base64
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from . import jra_skill, web_skill, yandex_home
from ..core.instructions import PROMPT_FILENAME, Instructions
from .uk_rf import CriminalCode


def tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {
            "type": "object", "properties": properties,
            "required": required, "additionalProperties": False,
        },
    }}


STRING = {"type": "string"}
PATH = {"path": STRING}
TOOLS = [
    tool("list_directory", "List children and applicable AGENTS.md. Start here for a new directory.", {
        **PATH, "offset": {"type": "integer", "minimum": 0},
    }, ["path"]),
    tool("read_file", "Read a UTF-8 file starting at a 1-based line number.", {
        **PATH, "start": {"type": "integer", "minimum": 1},
    }, ["path"]),
    tool("edit_file", "Replace one exact match in a UTF-8 file. Empty old text creates a new file.", {
        **PATH, "old": STRING, "new": STRING,
    }, ["path", "old", "new"]),
    tool("load_skill", "Read a task workflow and its directory. Apply it under the system prompt.", {
        "name": STRING,
    }, ["name"]),
    tool("shell", "Execute a command in Docker. List the working directory first to get its AGENTS.md.", {
        **PATH, "command": STRING,
    }, ["path", "command"]),
]


UK_RF_SKILL = "uk-rf"
UK_RF_TOOLS = [
    tool("uk_rf_search", "Find Criminal Code of Russia articles by number or title keywords.", {
        "query": STRING,
    }, ["query"]),
    tool("uk_rf_article", "Read the article and source edition. Continue at next_offset.", {
        "number": STRING, "offset": {"type": "integer", "minimum": 0},
    }, ["number"]),
]

JRA_SKILL = "jra-racing"
JRA_FILTERS = {
    "year": {"type": "integer", "minimum": 2000, "maximum": 2100},
    "month": {"type": "integer", "minimum": 1, "maximum": 12},
    "week_of": {"type": "string", "description": "ISO date or 'current' for the current week in Japan"},
    "grade": STRING, "name": STRING,
}
JRA_OFFSET = {"type": "integer", "minimum": 0}
JRA_TOOLS = [
    tool("jra_schedule", "Read the official JRA graded-race calendar. Continue at next_offset.", {
        **JRA_FILTERS, "offset": JRA_OFFSET,
    }, []),
    tool("jra_result", "Read official results for one named JRA race. Continue at next_offset. "
         "For the gap between adjacent finishers, use the lower finisher's margin only.", {
        "name": STRING, "year": JRA_FILTERS["year"],
        "race_date": {"type": "string", "description": "ISO date when a race name is ambiguous"},
        "top": {"type": "integer", "minimum": 0, "description": "Default 3; 0 means all finishers"},
        "offset": JRA_OFFSET,
        "include_pedigree": {"type": "boolean"}, "include_corners": {"type": "boolean"},
    }, ["name"]),
    tool("jra_export_calendar", "Create a new .ics file in the workspace from the JRA calendar.", {
        **JRA_FILTERS, **PATH,
    }, ["path"]),
]

WEB_SKILL = "web-search"
WEB_TOOLS = [
    tool("search_web", "Search the public web and return links with snippets.", {
        "query": STRING,
        "region": {"type": "string", "description": "Search region, e.g. ru-ru or us-en. Defaults to ru-ru."},
        "backend": {"type": "string", "description": "Omit or use auto unless DDGS is installed."},
        "timelimit": {"type": "string", "enum": list(web_skill.TIME_LIMITS)},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
        "page": {"type": "integer", "minimum": 1, "maximum": 10},
    }, ["query"]),
    tool("fetch_page_content", "Read a public HTML or text page. Continue at next_offset.", {
        "url": STRING, "offset": {"type": "integer", "minimum": 0},
        "max_chars": {"type": "integer", "minimum": 1, "maximum": 1200},
    }, ["url"]),
]

YANDEX_HOME_SKILL = "yandex-smart-home"
YANDEX_HOME_TOOLS = [
    tool("yandex_home_devices", "List devices in Yandex Smart Home. Continue at next_offset.", {
        "offset": {"type": "integer", "minimum": 0},
    }, []),
    tool("yandex_home_set_light", "Switch a Yandex Smart Home light on or off on explicit user request.", {
        "device_id": {"type": "string", "description": "ID returned by yandex_home_devices"},
        "enabled": {"type": "boolean"},
    }, ["device_id", "enabled"]),
]


CALENDAR_ACTIONS = ("list", "create", "update", "delete")
REMINDER_ACTIONS = ("list", "create", "cancel")
AGENDA_TOOLS = {
    "calendar": tool("calendar", "Local events. Time fields use ISO 8601 with offset.", {
        "action": {"type": "string", "enum": list(CALENDAR_ACTIONS)}, "id": {"type": "integer"},
        "title": STRING, "starts_at": STRING, "ends_at": STRING,
        "start": STRING, "end": STRING, "offset": JRA_OFFSET,
    }, ["action"]),
    "reminders": tool("reminders", "Local reminders. Set at (ISO 8601 with offset) or in_seconds.", {
        "action": {"type": "string", "enum": list(REMINDER_ACTIONS)}, "id": {"type": "integer"},
        "text": STRING, "at": STRING, "in_seconds": {"type": "integer"}, "offset": JRA_OFFSET,
    }, ["action"]),
}


WSLG_X11_DIRECTORY = Path("/mnt/wslg/.X11-unix")


class NativeTools:
    def __init__(
        self, instructions: Instructions, cwd: Path, image: str | None, shell: str, *, agenda=None, wslg_gui=False,
    ):
        self.instructions = instructions
        self.root = instructions.root
        self.cwd = cwd
        self.image = image
        self.shell_name = shell
        self.wslg_gui = wslg_gui
        self.skills = instructions.skills()
        self.seen_guidance = instructions.guidance(cwd)
        self.criminal_code = CriminalCode() if UK_RF_SKILL in self.skills else None
        self.agenda = agenda
        self.agenda_tools = {
            name: definition for name, definition in AGENDA_TOOLS.items()
            if agenda is not None and name in self.skills
        }

    def definitions(self) -> list[dict]:
        definitions = TOOLS if self.image else TOOLS[:-1]
        if self.criminal_code:
            definitions = definitions + UK_RF_TOOLS
        if JRA_SKILL in self.skills:
            definitions = definitions + JRA_TOOLS
        if WEB_SKILL in self.skills:
            definitions = definitions + WEB_TOOLS
        if YANDEX_HOME_SKILL in self.skills:
            definitions = definitions + YANDEX_HOME_TOOLS
        return definitions + list(self.agenda_tools.values())

    def jra_export_calendar(self, path: str, **filters):
        target = self.instructions.path(str(self.cwd / path))
        if target.suffix.lower() != ".ics":
            raise ValueError("Укажите путь к новому файлу .ics.")
        races = jra_skill.filtered_schedule(**filters)
        if not races:
            raise ValueError("По выбранным условиям скачек нет.")
        result = self.call("edit_file", {"path": path, "old": "", "new": jra_skill.calendar_text(races)})
        if isinstance(result, dict):
            return result
        return {"path": target.relative_to(self.root).as_posix(), "events": len(races)}

    def jra_result_with_reference(self, arguments):
        result = jra_skill.result_page(**arguments)
        rows = [
            row for row in result.get("items", ())
            if isinstance(row.get("margin"), str) and row["margin"]
            and row["margin"][0].isalpha()
        ] if result["status"] == "ok" else []
        if not rows:
            return result

        path = self.skills[JRA_SKILL][1].parent / "references" / "symbols.md"
        try:
            reference = self.instructions.read_if_present(path)
        except (OSError, ValueError):
            return result
        if not reference:
            return result

        meanings = {}
        for line in reference.splitlines():
            label, separator, meaning = line.removeprefix("- ").partition(":")
            if line.startswith("- ") and separator:
                for alias in label.split("/"):
                    meanings[alias.strip().casefold()] = meaning.strip()
        for row in rows:
            if meaning := meanings.get(row["margin"].strip().casefold()):
                row["margin_meaning"] = meaning
        result["margin_reference"] = path.relative_to(self.root).as_posix()
        return result

    def skill_for_tool(self, name, arguments):
        if name == "load_skill":
            skill = arguments.get("name")
            return skill if isinstance(skill, str) and skill in self.skills else None
        if name in self.agenda_tools:
            return name
        for skill, definitions in (
            (UK_RF_SKILL, UK_RF_TOOLS), (JRA_SKILL, JRA_TOOLS), (WEB_SKILL, WEB_TOOLS),
            (YANDEX_HOME_SKILL, YANDEX_HOME_TOOLS),
        ):
            if any(item["function"]["name"] == name for item in definitions):
                return skill
        return None

    def skill_markdown_file(self, tool, arguments):
        if tool == "load_skill":
            skill = self.skill_for_tool(tool, arguments)
            if skill:
                return skill, self.skills[skill][1].relative_to(self.root).as_posix()
        elif tool == "read_file" and isinstance(arguments.get("path"), str):
            try:
                path = self.instructions.path(str(self.cwd / arguments["path"]))
            except (OSError, RuntimeError, ValueError):
                return None
            if path.suffix.lower() == ".md":
                for skill, (_, instructions_path) in self.skills.items():
                    if path.is_relative_to(instructions_path.parent):
                        return skill, path.relative_to(self.root).as_posix()
        return None

    def load_skill(self, name: str) -> dict:
        _, path = self.skills[name]
        return {
            "directory": path.parent.relative_to(self.root).as_posix(),
            "instructions": self.instructions.read_if_present(path),
        }

    def list_directory(self, path: Path, offset: int = 0) -> dict:
        if type(offset) is not int or offset < 0:
            raise ValueError("Смещение должно быть целым числом от 0.")
        entries = sorted(
            (entry for entry in path.iterdir() if entry != self.root / PROMPT_FILENAME),
            key=lambda entry: entry.name,
        )
        page = []
        for entry in entries[offset:offset + 25]:
            kind = "file"
            if entry.is_symlink():
                kind = "symlink"
            elif entry.is_dir():
                kind = "directory"
            page.append({"name": entry.name, "type": kind})
        next_offset = offset + len(page)
        return {
            "entries": page,
            "total": len(entries),
            "next_offset": next_offset if next_offset < len(entries) else None,
        }

    def read_file(self, path: Path, start: int = 1) -> dict:
        if type(start) is not int or start < 1 or not path.is_file():
            raise ValueError("Укажите обычный файл и номер строки от 1.")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for _ in range(start - 1):
                if not stream.readline():
                    return {"text": "", "next_line": None}
            lines = []
            size = 0
            for _ in range(80):
                line = stream.readline(4001)
                if len(line) > 4000:
                    raise ValueError("Строка длиннее 4000 символов.")
                if not line:
                    return {"text": "".join(lines), "next_line": None}
                if size + len(line) > 4000:
                    break
                lines.append(line)
                size += len(line)
        return {"text": "".join(lines), "next_line": start + len(lines)}

    def edit_file(self, path: Path, old: str, new: str) -> str:
        if not old:
            with path.open("x", encoding="utf-8", newline="") as stream:
                stream.write(new)
            return "Файл создан."
        if not path.is_file():
            raise ValueError("Укажите обычный файл.")
        with path.open(encoding="utf-8", newline="") as stream:
            content = stream.read()
        if content.count(old) != 1:
            raise ValueError("Старый текст должен встречаться ровно один раз.")
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as stream:
            temp = Path(stream.name)
            try:
                stream.write(content.replace(old, new, 1))
                stream.close()
                temp.chmod(stat.S_IMODE(path.stat().st_mode))
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        return "Файл изменён."

    def shell(self, path: Path, command: str) -> dict:
        if not self.image or not path.is_dir():
            raise ValueError("Для shell нужен образ Docker и рабочий каталог.")
        if self.shell_name == "pwsh":
            encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
            shell_command = ["pwsh", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
        else:
            shell_command = ["sh", "-c", command]
        name = f"ai-agent-{uuid4().hex}"
        argv = [
            "docker", "run", "--rm", "--name", name, "--network", "none",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
            "--mount", f"type=bind,source={self.root},target=/workspace",
            "--workdir", "/workspace/" + path.relative_to(self.root).as_posix(),
        ]
        if os.name == "posix":
            argv.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
        if self.wslg_gui:
            display = os.environ.get("DISPLAY", "")
            match = re.fullmatch(r":([0-9]+)(?:\.[0-9]+)?", display)
            if not match or not (WSLG_X11_DIRECTORY / f"X{match[1]}").is_socket():
                raise ValueError("Дисплей WSLg недоступен. Проверьте DISPLAY и X11-сокет в /mnt/wslg/.X11-unix.")
            argv.extend([
                "--mount", f"type=bind,source={WSLG_X11_DIRECTORY},target=/tmp/.X11-unix,readonly",
                "--env", f"DISPLAY={display}",
            ])
        with tempfile.TemporaryDirectory(prefix="ai-agent-shell-") as scratch, tempfile.TemporaryFile() as output:
            private_prompt = self.root / PROMPT_FILENAME
            if private_prompt.exists() or private_prompt.is_symlink():
                if private_prompt.is_symlink() or not private_prompt.is_file():
                    raise ValueError("SYSTEM_PROMPT.md должен быть обычным файлом.")
                if private_prompt.stat().st_nlink != 1:
                    raise ValueError("У файла системного промпта не должно быть жёстких ссылок.")
                mask = Path(scratch) / PROMPT_FILENAME
                mask.touch()
                argv.extend([
                    "--mount", f"type=bind,source={mask},target=/workspace/{PROMPT_FILENAME},readonly",
                ])
            try:
                result = subprocess.run(
                    [*argv, self.image, *shell_command], stdout=output,
                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=45,
                )
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
                raise ValueError("Истекло время выполнения команды.") from None
            output.seek(0)
            return {"exit_code": result.returncode, "output": output.read(4000).decode("utf-8", "replace")}

    def call(self, name: str, arguments: dict, *, search_diagnostics=None):
        if name == "load_skill":
            return self.load_skill(**arguments)
        if name in self.agenda_tools:
            action = arguments.get("action")
            allowed = CALENDAR_ACTIONS if name == "calendar" else REMINDER_ACTIONS
            if action not in allowed:
                raise ValueError("Неизвестная операция календаря или напоминаний.")
            prefix = "calendar" if name == "calendar" else "reminder"
            fields = {key: value for key, value in arguments.items() if key != "action"}
            return getattr(self.agenda, f"{prefix}_{action}")(**fields)
        if WEB_SKILL in self.skills:
            if name == "search_web":
                return web_skill.search_web(**arguments, diagnostics=search_diagnostics)
            if name == "fetch_page_content":
                return web_skill.fetch_page_content(**arguments)
        if YANDEX_HOME_SKILL in self.skills:
            if name == "yandex_home_devices":
                return yandex_home.list_devices(**arguments)
            if name == "yandex_home_set_light":
                return yandex_home.set_light(**arguments)
        if JRA_SKILL in self.skills:
            if name == "jra_schedule":
                return jra_skill.schedule_page(**arguments)
            if name == "jra_result":
                return self.jra_result_with_reference(arguments)
            if name == "jra_export_calendar":
                return self.jra_export_calendar(**arguments)
        if self.criminal_code:
            if name == "uk_rf_search":
                return self.criminal_code.search(**arguments)
            if name == "uk_rf_article":
                return self.criminal_code.article(**arguments)
        implementation = {
            "list_directory": self.list_directory, "read_file": self.read_file,
            "edit_file": self.edit_file, "shell": self.shell,
        }[name]
        arguments = dict(arguments)
        path = self.instructions.path(str(self.cwd / arguments.pop("path")))
        directory = path if name in {"list_directory", "shell"} else path.parent
        guides = self.instructions.guidance(directory)
        changed = {key: value for key, value in guides.items() if self.seen_guidance.get(key) != value}
        if name in {"edit_file", "shell"} and changed:
            self.seen_guidance.update(changed)
            return {"status": "Прочитайте инструкции и повторите вызов.", "instructions": changed}
        if name == "list_directory":
            changed = guides
        result = implementation(path, **arguments)
        self.seen_guidance.update(changed)
        return {"result": result, "instructions": changed} if changed else result
