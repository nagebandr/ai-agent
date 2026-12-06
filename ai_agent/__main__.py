import json
from argparse import ArgumentParser
from os import environ
from pathlib import Path
from time import sleep, time

from .agent import Agent
from .gateway import GatewayClient
from .generation import DEFAULT_CONTEXT_WINDOW, GenerationLimits
from .instructions import Instructions
from .native import NativeTools
from .store import Store
from .telemetry import Trace
from .web import serve


def main() -> None:
    parser = ArgumentParser(
        prog="python -m ai_agent",
        description="Персональный агент с нативными инструментами через LiteLLM Proxy.",
    )
    parser.add_argument("prompt", nargs="?", help="Сообщение агенту")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="Интерактивный CLI")
    mode.add_argument("--web", action="store_true", help="Локальный веб-интерфейс")
    mode.add_argument("--new-chat", action="store_true", help="Начать чат с пустой историей")
    mode.add_argument("--usage", action="store_true", help="Расход токенов по моделям")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", type=Path, default=environ.get("AI_AGENT_WORKSPACE"))
    parser.add_argument("--cwd", type=Path, help="Стартовый каталог относительно workspace")
    parser.add_argument(
        "--system-prompt-file", type=Path, default=environ.get("AI_AGENT_SYSTEM_PROMPT_FILE"),
        help="UTF-8-файл системного промпта (по умолчанию SYSTEM_PROMPT.md в корне)",
    )
    parser.add_argument("--mcp-config", type=Path, default=environ.get("AI_AGENT_MCP_CONFIG"))
    parser.add_argument("--docker-image", default=environ.get("AI_AGENT_DOCKER_IMAGE"))
    parser.add_argument("--shell", choices=("sh", "pwsh"), default="sh")
    parser.add_argument(
        "--context-window", type=int,
        default=environ.get("AI_AGENT_CONTEXT_WINDOW", DEFAULT_CONTEXT_WINDOW),
    )
    args = parser.parse_args()
    if args.prompt is None and not (args.interactive or args.web or args.usage or args.new_chat):
        parser.print_help()
        return
    if args.prompt is not None and (args.interactive or args.web or args.usage or args.new_chat):
        parser.error("Передайте сообщение или выберите режим.")
    if args.docker_image and args.docker_image.startswith("-"):
        parser.error("Некорректный образ Docker.")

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
        budget = int(environ.get("AI_AGENT_TOKEN_BUDGET", "0"))
        if budget < 0:
            raise ValueError("Бюджет должен быть неотрицательным.")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    relative_cwd = cwd.relative_to(root).as_posix()
    gateway = GatewayClient(
        url=environ.get("AI_AGENT_GATEWAY_URL", "http://127.0.0.1:4000/v1"),
        model=environ.get("AI_AGENT_MODEL", "gigachat-lightning"),
        api_key=environ.get("AI_AGENT_GATEWAY_KEY"),
    )

    def run(job, history, memory, summary):
        trace = Trace(store, job, environ.get("AI_AGENT_OTLP_TRACES_URL"))
        started = time()
        error = None
        try:
            tools = NativeTools(instructions, instructions.path(job["cwd"]), args.docker_image, args.shell)
            agent = Agent(
                gateway,
                tools,
                args.mcp_config,
                args.context_window,
                trace.record,
                budget,
                sum(row["total_tokens"] for row in store.usage()),
            )
            return agent.run(job["prompt"], history, memory, summary)
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            trace.record("task", started, error=error, source=job["source"])
            trace.export()

    def ask(prompt):
        job = store.submit(relative_cwd, prompt, "cli")
        while True:
            store.drain(run, until=job)
            result = store.get(job)
            if result["status"] in {"done", "failed"}:
                return result
            sleep(0.2)

    def new_chat():
        print(f"Создан новый чат №{store.new_chat()}.")

    try:
        if args.new_chat:
            new_chat()
        elif args.usage:
            print(json.dumps(store.usage(), ensure_ascii=False, indent=2))
        elif args.web:
            serve(store, run, relative_cwd, args.port)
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
