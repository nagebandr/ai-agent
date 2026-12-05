from argparse import ArgumentParser
from datetime import UTC, datetime

from ai_agent.agent import Agent, AgentError, Tool
from ai_agent.gateway import GatewayError, LiteLLMGateway
from ai_agent.telemetry import configure_logging, tracing_from_env


def _utc_time(arguments: dict) -> str:
    if arguments:
        raise ValueError("This tool takes no arguments.")
    return datetime.now(UTC).isoformat(timespec="seconds")


def main() -> int:
    parser = ArgumentParser(
        prog="python -m ai_agent",
        description="Выполнить один запрос к ИИ-агенту через LiteLLM Proxy.",
    )
    parser.add_argument("prompt", nargs="?", help="Текст запроса.")
    args = parser.parse_args()
    if args.prompt is None:
        parser.print_help()
        return 0
    if not args.prompt.strip():
        parser.error("Текст запроса пуст.")

    demo_tool = Tool(
        "utc_time",
        "Get the current date and time in UTC. Takes no arguments.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        _utc_time,
    )
    configure_logging()
    try:
        agent = Agent(LiteLLMGateway.from_env(), [demo_tool])
        with tracing_from_env():
            result = agent.run([{"role": "user", "content": args.prompt}])
    except (AgentError, GatewayError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(result.answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
