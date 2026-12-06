# ai-agent

<img src="assets/logo.png" alt="Логотип ai-agent" width="220">

Проект персонального ИИ-ассистента на Python. Ядро выполняет нативные вызовы инструментов, а все запросы к моделям идут через LiteLLM Proxy.

## Локальный запуск

Нужны Python 3.12 или новее, Docker и Docker Compose. Из корня репозитория в PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[telemetry]"
Copy-Item .env.example .env
```

На Linux и macOS:

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -e '.[telemetry]'
cp .env.example .env
```

В `.env` укажите ключ провайдера `OPENAI_API_KEY`, случайный шестнадцатеричный пароль `POSTGRES_PASSWORD` и два отдельных случайных ключа с префиксом `sk-` для `LITELLM_MASTER_KEY` и `LITELLM_SALT_KEY`. Для генерации каждого случайного значения можно выполнить `python -c "import secrets; print(secrets.token_hex(32))"`.

```sh
docker compose up -d --wait --wait-timeout 180
```

Откройте [LiteLLM Admin UI](http://127.0.0.1:4000/ui). Войдите как `admin`, используя `LITELLM_MASTER_KEY` в качестве пароля. В разделе **Virtual Keys** создайте ключ агента с доступом к моделям `agent` и `agent-economy`. Скопируйте его в `LITELLM_API_KEY` при запуске. Файл `.env` читает Docker Compose, а процесс Python получает клиентские настройки из переменных окружения.

```powershell
$env:LITELLM_API_KEY = '<виртуальный ключ LiteLLM>'
$env:OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = 'http://127.0.0.1:4318/v1/traces'
.\.venv\Scripts\python.exe -m ai_agent "Вызови utc_time и сообщи точное время UTC"
```

```sh
export LITELLM_API_KEY='<виртуальный ключ LiteLLM>'
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT='http://127.0.0.1:4318/v1/traces'
./.venv/bin/python -m ai_agent "Вызови utc_time и сообщи точное время UTC"
```

Агент по умолчанию обращается к `http://127.0.0.1:4000/v1`. При изменении `LITELLM_PORT` или подключении к командному шлюзу укажите его API URL в `LITELLM_BASE_URL`. Переменная `LITELLM_MODEL` выбирает псевдоним шлюза, по умолчанию `agent`. Ключ провайдера нужен только LiteLLM.

## Локальная модель

Для локальной модели запустите LiteLLM Proxy командой `litellm --config litellm.yaml`. Она направляет запросы
к локальному серверу модели на порту 8080. Передайте CLI имя маршрута:

```sh
LITELLM_MODEL=gigachat-lightning python -m ai_agent "Который сейчас час по UTC?"
```

По умолчанию CLI обращается к `http://127.0.0.1:4000/v1`.
Адрес можно задать через `LITELLM_BASE_URL`. Если шлюз требует ключ,
передайте его через `LITELLM_API_KEY`.

## Маршрутизация, расходы и трассировка

- LiteLLM направляет запросы `agent` в `gpt-4.1-mini` и при сбое маршрута может переключиться на `agent-economy` с моделью `gpt-4.1-nano`. Псевдонимы, резервный маршрут и бюджет определены в [infra/litellm.yaml](infra/litellm.yaml).
- LiteLLM хранит расходы и токены в PostgreSQL. В Admin UI откройте **Usage**, чтобы увидеть расходы по моделям и ключам. Общий бюджет шлюза составляет 5 USD на 30 дней. LiteLLM сверяется с уже учтёнными расходами, поэтому параллельные запросы и задержка записи могут привести к небольшому превышению. У отдельного виртуального ключа можно задать свой лимит. [Документация по бюджетам LiteLLM](https://docs.litellm.ai/docs/proxy/proxy_budget)
- Ответ агента выводится в stdout. JSON-события `agent.run`, `llm.request` и `tool.call` идут в stderr с длительностью и статусом. Для запросов к модели добавляются токены из ответа шлюза, для инструмента — имя зарегистрированного обработчика. Код агента не записывает в эти события промпты, ответы, аргументы или ключи.
- Откройте [Jaeger](http://127.0.0.1:16686), выберите сервис `ai-agent` и операцию `agent.run`. В трассе будут HTTP-вызовы шлюза, связанные спаны `litellm-proxy` и вызовы инструментов. Jaeger хранит трассы в памяти до перезапуска контейнера. Расходы остаются в томе PostgreSQL после `docker compose down`.

## Подключение подсистем

`Agent.run(messages)` принимает последовательность сообщений Chat Completions и возвращает `AgentResult` с финальным текстом `answer` и новыми сообщениями `messages`. Интерфейс добавляет пользовательский ввод, а память может сохранять новые сообщения результата. При сохранении пары «вызов инструмента и ответ» следует сохранять исходный `tool_call_id`.

Инструмент регистрируется через `Tool(name, description, parameters, handler)`. `parameters` содержит JSON Schema для модели. Синхронный `handler` принимает разобранный словарь аргументов, валидирует его по своим правилам и возвращает значение, сериализуемое в JSON. Это точка подключения инструментов песочницы и MCP. Демонстрационная команда регистрирует `utc_time`.

По умолчанию один запуск ограничен восемью запросами к модели и шестнадцатью вызовами инструментов. Ядро читает нативное поле `tool_calls`, выполняет обработчики по порядку и передаёт результаты сообщениями с ролью `tool`. Неизвестный инструмент, ошибки разбора аргументов и сбои обработчиков возвращаются модели в виде краткого кода ошибки.

## Разработка

В PyCharm выберите интерпретатор из `.venv`. Тесты идут через подставной шлюз и локальный HTTP-сервер. Для них достаточно Python, без запуска контейнеров и ключей API. В командах ниже `python` — интерпретатор из `.venv`.

```sh
python -m pip install ruff
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
```
