"""Bounded, library-free execution loop for native tool calling."""

import json
from contextlib import ExitStack
from subprocess import SubprocessError
from time import time

from .gateway import GatewayError
from .generation import COMPACTION_MAX_TOKENS, GenerationLimits, estimate
from .mcp import connect


MAX_STEPS = 12
MAX_TOOLS_PER_STEP = 8
MIN_TOOL_OUTPUT_BYTES = 160
MAX_TOOL_OUTPUT_BYTES = 6000
COMPACTION_INPUT_MARGIN = 100
COMPACTION_TRIM_MARGIN = 50
SUMMARY_PROMPT = "Кратко резюмируй диалог. Сохрани факты и незавершённые задачи."


class Agent:
    def __init__(self, gateway, native, mcp_config, window, record, budget=0, spent=0):
        self.gateway = gateway
        self.native = native
        self.mcp_config = mcp_config
        self.limits = GenerationLimits(window)
        self.record = record
        self.budget = budget
        self.spent = spent

    def chat(self, messages, tools=None, *, max_tokens=None):
        estimated = estimate([messages, tools])
        if estimated > self.limits.input_limit(max_tokens or 0):
            raise GatewayError("Запрос превышает окно контекста с учётом лимита ответа.")
        if self.budget and self.spent + estimated + (max_tokens or 0) > self.budget:
            raise GatewayError("Исчерпан бюджет токенов рабочего пространства.")
        started = time()
        usage = {}
        error = None
        try:
            message, usage = self.gateway.chat(messages, tools, max_tokens=max_tokens)
            if not usage.get("total_tokens"):
                generated = estimate(message)
                usage = {
                    "prompt_tokens": estimated,
                    "completion_tokens": generated,
                    "total_tokens": estimated + generated,
                    "estimated": True,
                }
            self.spent += usage["total_tokens"]
            return message
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            self.record(
                "llm", started, model=self.gateway.model,
                max_tokens=max_tokens, usage=usage, error=error,
            )

    def prepare_context(self, history, memory, summary, history_limit):
        summary_limit = self.limits.input_limit(COMPACTION_MAX_TOKENS) - COMPACTION_INPUT_MARGIN
        context = []
        if memory:
            context.append({"role": "user", "content": "Найденные прошлые сообщения:\n" + memory})
        if summary:
            context.append({"role": "user", "content": "Резюме прошлых сообщений:\n" + summary})
        recent = []
        while history and estimate([context, history]) > history_limit:
            recent.append(history.pop(0))
            recent.append(history.pop(0))
        if recent:
            source = [summary, *(
                f"{item['role']}: {item['content']}" for item in recent
            )]
            while len(source) > 2 and estimate("\n".join(source)) > summary_limit:
                source.pop(1)
            if estimate("\n".join(source)) > summary_limit:
                remaining = max(0, (summary_limit - COMPACTION_TRIM_MARGIN - estimate(summary)) * 2)
                source = [summary, source[-1].encode()[:remaining].decode("utf-8", "ignore")]
            if estimate("\n".join(source)) <= summary_limit:
                compacted = self.chat([
                    {"role": "system", "content": SUMMARY_PROMPT},
                    {"role": "user", "content": "\n".join(source)},
                ], max_tokens=COMPACTION_MAX_TOKENS).get("content")
                if isinstance(compacted, str) and compacted.strip():
                    summary = compacted
                    context = [{"role": "user", "content": "Резюме прошлых сообщений:\n" + summary}]
        while context and estimate([context, history]) > history_limit:
            context.pop(0)

        return context, summary

    def run(self, prompt, history, memory, summary):
        limit = self.limits.input_limit()
        with ExitStack() as stack:
            external, handlers = connect(stack, self.mcp_config)
            native_definitions = self.native.definitions()
            native_names = {item["function"]["name"] for item in native_definitions}
            definitions = native_definitions + external
            system_text = self.native.instructions.system(self.native.cwd, self.native.skills)
            system = {"role": "system", "content": system_text}
            user = {"role": "user", "content": prompt}
            fixed = estimate([system, user, definitions])
            if fixed >= limit:
                raise GatewayError("Инструкции, инструменты и запрос превышают окно контекста.")
            context, summary = self.prepare_context(
                history, memory, summary, (limit - fixed) // 2
            )

            groups = []
            for _ in range(MAX_STEPS):
                prefix = [system, *context, *history, user]
                while groups and estimate([prefix, groups, definitions]) > limit:
                    if len(groups) > 1:
                        groups.pop(0)
                    elif history:
                        del history[:2]
                        prefix = [system, *context, *history, user]
                    elif context:
                        context.pop(0)
                        prefix = [system, *context, user]
                    else:
                        raise GatewayError("Вызов инструмента превышает окно контекста.")
                messages = [*prefix, *(item for group in groups for item in group)]
                message = self.chat(messages, definitions)
                calls = message.get("tool_calls", [])
                truncated = message.pop("finish_reason", None) == "length"
                if truncated and (calls or not message["content"]):
                    raise GatewayError("Модель достигла лимита генерации на шлюзе.")
                if not calls:
                    answer = message["content"]
                    if isinstance(answer, str) and answer.strip():
                        return answer, history, summary
                    raise GatewayError("Модель вернула пустой текстовый ответ.")
                if len(calls) > MAX_TOOLS_PER_STEP:
                    raise GatewayError(f"Слишком много инструментов за шаг. Максимум {MAX_TOOLS_PER_STEP}.")
                allowance = max(
                    MIN_TOOL_OUTPUT_BYTES,
                    min(MAX_TOOL_OUTPUT_BYTES, (limit - fixed) * 2 // len(calls)),
                )
                groups.append([
                    message,
                    *(self.call_tool(call, native_names, handlers, allowance) for call in calls),
                ])
        raise GatewayError("Достигнут предел шагов. Уточните задачу или продолжите её новым сообщением.")

    def call_tool(self, call, native_names, handlers, allowance):
        name = call["function"]["name"]
        started = time()
        error = None
        try:
            arguments = json.loads(call["function"]["arguments"])
            if not isinstance(arguments, dict):
                raise ValueError("Аргументы должны быть объектом.")
            if name in handlers:
                client, remote_name = handlers[name]
                result = client.request("tools/call", {"name": remote_name, "arguments": arguments})
            elif name in native_names:
                result = self.native.call(name, arguments)
            else:
                raise ValueError("Неизвестный инструмент.")
        except (OSError, ValueError, KeyError, TypeError, SubprocessError) as exc:
            error = type(exc).__name__
            result = {"error": str(exc)}
        self.record("tool", started, tool=name, error=error)
        content = self.encode_tool_result(result, allowance)
        return {"role": "tool", "tool_call_id": call["id"], "content": content}

    @staticmethod
    def encode_tool_result(result, allowance):
        content = json.dumps(result, ensure_ascii=False)
        if len(content.encode("utf-8")) <= allowance:
            return content
        # Keep the tool message parseable even when its content exceeds the budget.
        low, high = 0, min(len(content), allowance)
        while low < high:
            middle = (low + high + 1) // 2
            preview = json.dumps({"truncated": True, "preview": content[:middle]}, ensure_ascii=False)
            if len(preview.encode("utf-8")) <= allowance:
                low = middle
            else:
                high = middle - 1
        return json.dumps({"truncated": True, "preview": content[:low]}, ensure_ascii=False)
