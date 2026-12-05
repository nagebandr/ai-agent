"""Provider-independent agent loop and tool registration contract."""

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from ai_agent.telemetry import Attribute, observe

type Message = dict[str, Any]


class AgentError(RuntimeError):
    """The model did not produce a usable answer within the run limits."""


@dataclass(frozen=True)
class Completion:
    message: Message
    finish_reason: str
    usage: dict[str, int] | None = None


class ChatGateway(Protocol):
    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]
    ) -> Completion: ...


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]

    def definition(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True)
class AgentResult:
    answer: str
    messages: tuple[Message, ...]


class Agent:
    def __init__(
        self,
        gateway: ChatGateway,
        tools: Iterable[Tool] = (),
        *,
        max_steps: int = 8,
        max_tool_calls: int = 16,
    ) -> None:
        if max_steps < 1 or max_tool_calls < 1:
            raise ValueError("Agent limits must be positive.")
        self.gateway = gateway
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name):
                raise ValueError("Invalid tool name.")
            if tool.name in self._tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            self._tools[tool.name] = tool

    def run(self, messages: Sequence[Message]) -> AgentResult:
        """Return the answer and newly generated assistant/tool messages."""
        with observe("agent.run", model_steps=0, tool_calls=0) as event:
            return self._run(messages, event)

    def _run(
        self, messages: Sequence[Message], event: dict[str, Attribute]
    ) -> AgentResult:
        conversation = list(messages)
        definitions = [tool.definition() for tool in self._tools.values()]
        used_ids: set[str] = set()

        for step in range(1, self.max_steps + 1):
            event["model_steps"] = step
            completion = self.gateway.complete(conversation, definitions)
            assistant = completion.message
            calls = assistant.get("tool_calls")
            if assistant.get("role") != "assistant":
                raise AgentError(
                    "Gateway response did not contain an assistant message."
                )
            if calls is None or calls == []:
                content = assistant.get("content")
                if completion.finish_reason != "stop" or not isinstance(content, str):
                    raise AgentError("The model did not finish with a text answer.")
                conversation.append(assistant)
                return AgentResult(content, tuple(conversation[len(messages) :]))

            if completion.finish_reason != "tool_calls" or not isinstance(calls, list):
                raise AgentError("The model returned an incomplete tool call.")
            if (
                step == self.max_steps
                or len(used_ids) + len(calls) > self.max_tool_calls
            ):
                raise AgentError("Agent limit reached before the next tool batch.")

            # Validate the entire batch before executing any of its handlers.
            batch = [self._parse_call(call) for call in calls]
            for call_id, _, _ in batch:
                if call_id in used_ids:
                    raise AgentError("The model repeated a tool call ID.")
                used_ids.add(call_id)
            event["tool_calls"] = len(used_ids)
            conversation.append(assistant)
            for call_id, name, arguments in batch:
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": self._run_tool(name, arguments),
                    }
                )
        raise AgentError("Agent step limit reached.")

    @staticmethod
    def _parse_call(call: Any) -> tuple[str, str, str]:
        if isinstance(call, dict) and call.get("type") == "function":
            call_id = call.get("id")
            function = call.get("function")
            if isinstance(call_id, str) and call_id and isinstance(function, dict):
                name = function.get("name")
                arguments = function.get("arguments")
                if isinstance(name, str) and isinstance(arguments, str):
                    return call_id, name, arguments
        raise AgentError("The model returned a malformed tool call.")

    def _run_tool(self, name: str, arguments: str) -> str:
        tool = self._tools.get(name)
        with observe("tool.call") as event:
            if tool is None:
                event["error.type"] = "unknown_tool"
                return '{"error": "unknown_tool"}'
            event["tool.name"] = tool.name
            try:
                parsed = json.loads(arguments)
            except (ValueError, RecursionError):
                parsed = None
            if not isinstance(parsed, dict):
                event["error.type"] = "invalid_arguments"
                return '{"error": "invalid_arguments"}'
            try:
                return json.dumps(
                    {"result": tool.handler(parsed)},
                    ensure_ascii=False,
                    allow_nan=False,
                )
            except Exception:  # noqa: BLE001 - tool failures are returned to the model.
                event["error.type"] = "tool_failed"
                return '{"error": "tool_failed"}'
