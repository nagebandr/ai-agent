import sys
import json
import requests
import os

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

if not GITHUB_TOKEN:
    sys.stderr.write("Критическая ошибка: GITHUB_TOKEN не задан!\n")
    sys.exit(1)

HEADERS = {
    "Authorization": f"Bearer {GITHUB_TOKEN}",
    "Accept": "application/vnd.github+json"
}

TOOLS = [
    {
        "name": "create_issue",
        "description": "Создает задачу в GitHub. Параметры: repo (owner/repo), title, body",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string"}
            },
            "required": ["repo", "title"]
        }
    },
    {
        "name": "list_prs",
        "description": "Список открытых PR. Параметры: repo (owner/repo)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"}
            },
            "required": ["repo"]
        }
    }
]

def send_response(response_dict):
    sys.stdout.write(json.dumps(response_dict) + "\n")
    sys.stdout.flush()

def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        
        req_id = req.get("id")
        method = req.get("method")
        
        # Обработка уведомлений (без id) — клиент шлет notifications/initialized
        if req_id is None:
            continue

        if method == "initialize":
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "github-mcp", "version": "1.0.0"}
                }
            })
            
        elif method == "tools/list":
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": TOOLS
                    # nextCursor не передаем, так как пагинация не нужна
                }
            })
            
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            args = params.get("arguments", {})
            
            try:
                if name == "create_issue":
                    url = f"https://api.github.com/repos/{args['repo']}/issues"
                    res = requests.post(url, headers=HEADERS, json={"title": args["title"], "body": args.get("body", "")})
                    text = f"Статус: {res.status_code}, Ответ: {res.text}"
                elif name == "list_prs":
                    url = f"https://api.github.com/repos/{args['repo']}/pulls?state=open"
                    res = requests.get(url, headers=HEADERS)
                    text = res.text
                else:
                    text = f"Неизвестный инструмент {name}"

                send_response({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text}]
                    }
                })
            except Exception as e:
                send_response({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Ошибка: {str(e)}"}],
                        "isError": True
                    }
                })

if __name__ == "__main__":
    main()