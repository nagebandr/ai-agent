# ai-agent

<img src="assets/logo.png" alt="Логотип ai-agent" width="220">

Проект ИИ-агента на Python. Сейчас в репозитории есть каркас проекта и точка входа для командной строки.

## Быстрый старт

Нужен Python 3.12 или новее. Из корня репозитория в PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m ai_agent --help
```

На Linux и macOS:

```sh
python3 -m venv .venv
./.venv/bin/python -m ai_agent --help
```

В PyCharm выберите интерпретатор из `.venv`. Команда запускается из корня проекта и использует только стандартную библиотеку Python.

## Разработка

- `ai_agent/` — код агента и точка входа `python -m ai_agent`.
- `assets/logo.png` — логотип проекта.
- `pyproject.toml` — метаданные проекта и настройки Ruff.

Для проверки кода и форматирования установите Ruff в виртуальное окружение и выполните команды ниже. Здесь `python` — интерпретатор из `.venv`.

```sh
python -m pip install ruff
python -m ruff check .
python -m ruff format --check .
```
