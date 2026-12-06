"""Minimal MCP client for containerized stdio servers."""

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from uuid import uuid4

from .native import tool


class MCPServer:
    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.responses = Queue()
        self.sequence = 0
        Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put(None)

    def request(self, method: str, params: dict, notification: bool = False):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        self.sequence += 1
        if not notification:
            message["id"] = self.sequence
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        if notification:
            return None
        deadline = monotonic() + 15
        for _ in range(100):
            try:
                line = self.responses.get(timeout=max(0, deadline - monotonic()))
            except Empty:
                raise ValueError(f"Тайм-аут MCP {method}.") from None
            if line is None:
                raise ValueError("MCP-сервер закрыл соединение.")
            response = json.loads(line)
            if "method" in response and "id" in response:
                self.process.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": response["id"],
                    "error": {"code": -32601, "message": "Method not found"},
                }) + "\n")
                self.process.stdin.flush()
            if "method" in response or response.get("id") != self.sequence:
                continue
            if "error" in response:
                raise ValueError(f"Ошибка MCP {method}: {response['error']}")
            return response["result"]
        raise ValueError(f"MCP не ответил на {method}.")


@contextmanager
def server(config: dict):
    name = f"ai-agent-mcp-{uuid4().hex}"
    image = config["image"]
    if not isinstance(image, str) or not image or image.startswith("-"):
        raise ValueError("Некорректный образ MCP.")
    arguments = config.get("args", [])
    if not isinstance(arguments, list) or not all(isinstance(arg, str) for arg in arguments):
        raise ValueError("Аргументы MCP должны быть массивом строк.")
    network = config.get("network", False)
    if network is False:
        network_arg = "none"
    elif network is True:
        network_arg = "bridge"
    elif isinstance(network, str) and network in {"bridge"}:
        network_arg = network
    else:
        raise ValueError("Некорректный режим сети MCP.")
    env_vars = config.get("env", {})
    if not isinstance(env_vars, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env_vars.items()):
        raise ValueError("Переменные окружения MCP должны быть словарем строк.")
    env_args = []
    for key, value in env_vars.items():
        env_args.extend(["-e", f"{key}={value}"])
    process = subprocess.Popen(
        ["docker", "run", "--rm", "-i", "--name", name, "--network", network_arg,
         "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
         "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
         *env_args, image, *arguments],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
    )
    try:
        client = MCPServer(process)
        result = client.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "ai-agent", "version": "0.1.0"},
        })
        if result["protocolVersion"] not in {"2025-06-18", "2025-03-26", "2024-11-05"}:
            raise ValueError("Неподдерживаемая версия MCP.")
        client.request("notifications/initialized", {}, notification=True)
        yield client
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        process.stdout.close()


def connect(stack, config_path: Path | None) -> tuple[list[dict], dict]:
    definitions = []
    handlers = {}
    if config_path is None:
        return definitions, handlers
    configs = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    for config in configs.values():
        client = stack.enter_context(server(config))
        cursor = None
        for _ in range(20):
            page = client.request("tools/list", {"cursor": cursor} if cursor else {})
            for entry in page["tools"]:
                alias = f"mcp_{len(handlers) + 1}"
                definition = tool(alias, f"{entry['name']}: {entry.get('description', '')}", {}, [])
                definition["function"]["parameters"] = entry["inputSchema"]
                definitions.append(definition)
                handlers[alias] = (client, entry["name"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        else:
            raise ValueError("Слишком много страниц инструментов MCP.")
    return definitions, handlers
