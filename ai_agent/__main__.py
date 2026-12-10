import json
from argparse import ArgumentParser
from dataclasses import replace
from os import environ
from pathlib import Path
from time import sleep, time

from .core.agent import Agent
from .core.gateway import GatewayClient
from .core.generation import DEFAULT_CONTEXT_WINDOW, GenerationLimits
from .core.instructions import Instructions
from .core.model_profiles import DEFAULT_MODEL, MODEL_CONTEXT_WINDOW, MODEL_LABELS
from .core.model_router import ModelRouter
from .core.store import Store
from .core.telemetry import Trace
from .interfaces.telegram import TelegramBot, TelegramClient
from .interfaces.web import serve
from .tools.agenda import Agenda
from .tools.native import NativeTools

DEFAULT_GATEWAY_URL = "http://127.0.0.1:4000/v1"


def main() -> None:
    parser = ArgumentParser(
        prog="python -m ai_agent",
        description="Персональный агент с нативными инструментами через LiteLLM Proxy.",
    )
    parser.add_argument("prompt", nargs="?", help="Сообщение агенту")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="Интерактивный CLI")
    mode.add_argument("--web", action="store_true", help="Локальный веб-интерфейс")
    mode.add_argument("--telegram", action="store_true", help="Бот в личном чате Telegram")
    mode.add_argument("--chats", action="store_true", help="Список общих диалогов")
    mode.add_argument("--new-chat", action="store_true", help="Начать чат с пустой историей")
    mode.add_argument("--usage", action="store_true", help="Расход токенов по моделям")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--chat", type=int, help="ID диалога для CLI или Telegram")
    parser.add_argument("--workspace", type=Path, default=environ.get("AI_AGENT_WORKSPACE"))
    parser.add_argument("--cwd", type=Path, help="Стартовый каталог относительно workspace")
    parser.add_argument(
        "--system-prompt-file", type=Path, default=environ.get("AI_AGENT_SYSTEM_PROMPT_FILE"),
        help="UTF-8-файл системного промпта (по умолчанию SYSTEM_PROMPT.md в корне)",
    )
    parser.add_argument("--mcp-config", type=Path, default=environ.get("AI_AGENT_MCP_CONFIG"))
    parser.add_argument("--docker-image", default=environ.get("AI_AGENT_DOCKER_IMAGE"))
    parser.add_argument("--shell", choices=("sh", "pwsh"), default="sh")
    parser.add_argument("--wslg-gui", action="store_true", help="Подключить X11-дисплей WSLg к Docker shell")
    parser.add_argument(
        "--context-window", type=int,
        default=environ.get("AI_AGENT_CONTEXT_WINDOW", DEFAULT_CONTEXT_WINDOW),
    )
    args = parser.parse_args()
    if args.prompt is None and not (
        args.interactive or args.web or args.telegram or args.chats or args.usage or args.new_chat
    ):
        parser.print_help()
        return
    if args.prompt is not None and (
        args.interactive or args.web or args.telegram or args.chats or args.usage or args.new_chat
    ):
        parser.error("Передайте сообщение или выберите режим.")
    if args.chat is not None and not (args.prompt is not None or args.interactive or args.telegram):
        parser.error("--chat используется с сообщением, --interactive или --telegram.")
    if args.chat is not None and not 0 < args.chat < 2**63:
        parser.error("Некорректный номер чата.")
    if args.docker_image and args.docker_image.startswith("-"):
        parser.error("Некорректный образ Docker.")
    if args.wslg_gui and not args.docker_image:
        parser.error("--wslg-gui требует --docker-image.")

    current = Path.cwd()
    root = args.workspace or next(
        (path for path in (current, *current.parents) if (path / ".git").exists()), current
    )
    root = root.resolve()
    if not root.is_dir():
        parser.error("Рабочая папка должна существовать.")
    try:
        GenerationLimits(args.context_window)
        instructions = Instructions(root, args.system_prompt_file)
        cwd = instructions.path(str(args.cwd or (current if current.is_relative_to(root) else root)))
        if not cwd.is_dir():
            raise ValueError("Стартовый каталог должен существовать.")
        store = Store(root)
        agenda = Agenda(store)
        if args.chat is not None and not store.has_chat(args.chat):
            raise ValueError("Чат не найден. Используйте --chats для списка диалогов.")
        budget = int(environ.get("AI_AGENT_TOKEN_BUDGET", "0"))
        if budget < 0:
            raise ValueError("Бюджет должен быть неотрицательным.")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    relative_cwd = cwd.relative_to(root).as_posix()
    gateway = GatewayClient(
        url=environ.get("AI_AGENT_GATEWAY_URL", DEFAULT_GATEWAY_URL),
        model=environ.get("AI_AGENT_MODEL", DEFAULT_MODEL),
        api_key=environ.get("AI_AGENT_GATEWAY_KEY"),
    )
    router_url = environ.get("AI_AGENT_MODEL_ROUTER_URL")
    if router_url is None and gateway.url.rstrip("/") == DEFAULT_GATEWAY_URL:
        router_url = "http://127.0.0.1:8080"
    router = ModelRouter(router_url) if router_url else None

    def run(job, history, memory, summary):
        trace = Trace(store, job, environ.get("AI_AGENT_OTLP_TRACES_URL"))
        started = time()
        error = None
        work_started = False
        try:
            model = job["model"]
            job_gateway = replace(gateway, model=model) if model else gateway
            window = min(args.context_window, MODEL_CONTEXT_WINDOW) if model else args.context_window
            if router is not None and job_gateway.model in MODEL_LABELS:
                router.prepare(job_gateway.model, trace.model_switch)
            started = time()
            trace.phase("work_started", started)
            work_started = True
            tools = NativeTools(
                instructions, instructions.path(job["cwd"]), args.docker_image, args.shell,
                agenda=agenda, wslg_gui=args.wslg_gui,
            )
            agent = Agent(
                job_gateway,
                tools,
                args.mcp_config,
                window,
                trace.record,
                budget,
                sum(row["total_tokens"] for row in store.usage()),
                record_skill=lambda call_id, data: store.record_skill_call(job["trace"], call_id, data),
            )
            return agent.run(job["prompt"], history, memory, summary)
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            trace.record("task", started, error=error, source=job["source"], work_started=work_started)
            trace.export()

    selected_chat = args.chat

    def ask(prompt):
        job = store.submit(relative_cwd, prompt, "cli", selected_chat)
        while True:
            store.drain(run, until=job)
            result = store.get(job)
            if result is None:
                raise ValueError("Чат запроса удалён.")
            if result["status"] in {"done", "failed"}:
                return result
            sleep(0.2)

    def new_chat():
        nonlocal selected_chat
        selected_chat = store.new_chat()
        print(f"Создан новый чат №{selected_chat}.")

    try:
        if args.new_chat:
            new_chat()
        elif args.chats:
            for chat in store.list_chats():
                print(f"{chat['id']}\t{chat['title'] or '(пустой чат)'}")
        elif args.usage:
            print(json.dumps(store.usage(), ensure_ascii=False, indent=2))
        elif args.web:
            serve(store, run, relative_cwd, args.port, args.context_window, default_model=gateway.model)
        elif args.telegram:
            owner = environ.get("AI_AGENT_TELEGRAM_OWNER_ID", "")
            if not owner.isascii() or not owner.isdecimal():
                raise ValueError("Укажите числовой AI_AGENT_TELEGRAM_OWNER_ID.")
            client = TelegramClient(environ.get("AI_AGENT_TELEGRAM_TOKEN", ""))
            TelegramBot(client, store, relative_cwd, int(owner), selected_chat).serve(run)
        elif args.interactive:
            while True:
                prompt = input("> ")
                if prompt.strip() == "/new":
                    new_chat()
                elif prompt.strip():
                    result = ask(prompt)
                    print(result["answer"])
        else:
            result = ask(args.prompt)
            if result["status"] == "failed":
                parser.exit(1, f"Ошибка агента: {result['answer']}\n")
            print(result["answer"])
    except (KeyboardInterrupt, EOFError):
        return
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Ошибка агента: {exc}\n")


if __name__ == "__main__":
    main()
