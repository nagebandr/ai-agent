---
name: web-search
description: Метапоиск в Интернете (с фильтрацией по времени и поисковыми операторами) и извлечение чистого содержимого веб-страниц в формате Markdown через библиотеку ddgs.
---

# Поиск в Интернете

Навык предоставляет агенту инструменты для работы с веб-пространством в два шага:
1. **Поиск (`search_web`):** Быстрый поиск со сниппетами, фильтрацией по времени (`timelimit`), выбором региона и бэкенда (Google, Bing, Brave, Yandex, DuckDuckGo и др.).
2. **Чтение страницы (`fetch_page_content`):** Извлечение полного содержимого страницы в структурированном виде (**Markdown** по умолчанию: сохраняются заголовки, таблицы, списки, ссылки и блоки кода).

---

## Зависимости

```bash
pip install ddgs
```

---

## Рекомендуемый сценарий
1. Формирование поискового запроса:
    - Используйте операторы, если нужно: `site:github.com`, `filetype:pdf`, `site:docs.python.org`.
    - Если нужны свежие новости/релизы — укажите `timelimit="d"` (день), `"w"` (неделя) или `"m"` (месяц).
2. Первичный поиск: Вызовите `search_web(...)`.
3. Оценка сниппетов:
    - Если фактов в `body` достаточно для ответа — сформируйте ответ.
    - Если требуется полный текст или код — выберите 1–3 наиболее подходящих `href`.
4. Чтение страницы: Вызовите `fetch_page_content(url=...)`.
5. Синтез: Проанализируйте полученный Markdown и сформируйте ответ пользователю со ссылками на первоисточники.

---

## Использование в Python

```python
from web_tools import search_web, fetch_page_content

# --- Пример 1: Поиск свежих новостей за последнюю неделю ---
results = search_web(
    query="DeepSeek V3 technical report",
    max_results=5,
    timelimit="w",       # 'd' (день), 'w' (неделя), 'm' (месяц), 'y' (год)
    backend="auto",      # 'auto', 'google', 'bing', 'brave', 'duckduckgo', 'yandex'
    region="us-en"       # 'us-en', 'ru-ru', 'wt-wt'
)

# Результат:
# [
#   {"title": "...", "href": "https://...", "body": "..."},
#   ...
# ]

# --- Пример 2: Чтение содержимого страницы в Markdown ---
if results and results[0]["href"]:
    target_url = results[0]["href"]
    page_data = fetch_page_content(
        url=target_url,
        fmt="text_markdown", # 'text_markdown', 'text_plain', 'text_rich'
        max_chars=12000
    )

    if not page_data["error"]:
        print(page_data["content"])
    else:
        print(f"Ошибка загрузки: {page_data['error']}")
```

---

## Использование через CLI

Поиск свежих статей за месяц:
```bash
python web_tools.py search "Python 3.13 features" --timelimit m --max-results 5
```

Поиск документов определенного типа:

```bash
python web_tools.py search "Attention is all you need filetype:pdf" --max-results 3
```

Загрузка страницы в Markdown:

```bash
python web_tools.py fetch "https://docs.python.org/3/whatsnew/3.13.html" --fmt text_markdown --max-chars 8000
```

---

## Описание параметров

### `search_web`
- `query` (str): Текст запроса (поддерживает `site:`, `filetype:`).
- `max_results` (int, по умолчанию 5): Лимит результатов.
- `timelimit` (str | None, по умолчанию `None`): Фильтр по времени:
    - `"d"` — за последние 24 часа;
    - `"w"` — за последнюю неделю;
    - `"m"` — за последний месяц;
    - `"y"` — за последний год.
- `backend` (str, по умолчанию `'auto'`): Бэкенд поисковика (`auto`, `google`, `bing`, `brave`, `duckduckgo`, `yandex`, `wikipedia`).
- `region` (str, по умолчанию `'us-en'`): Регион поиска.
- `page` (int, по умолчанию 1): Номер страницы выдачи.
- `safesearch` (str, по умолчанию 'moderate'): `'on'`, `'moderate'`, `'off'`.

### `fetch_page_content`
- `url` (str): Полный адрес страницы (`http://` или `https://`).
- `fmt` (str, по умолчанию `'text_markdown'`):
    - `text_markdown` — HTML конвертируется в Markdown (сохраняются заголовки, списки, ссылки, таблицы);
    - `text_plain` — простой текст;
    - `text_rich` — форматированный текст без сырых URL;
    - `text` — исходный HTML.
- `max_chars` (int, по умолчанию `12000`): Ограничение длины возвращаемого текста.