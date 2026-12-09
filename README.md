# Госпромпт AI

![ГОСПРОМПТ — карта России в цветах триколора](./ai_agent/resources/web/images/logo.png)

<div align="center">
  <p><strong>Персональный интеллектуальный ассистент</strong></p>
  <p>Учебный программный комплекс · Лабораторная работа № 1</p>
  <p>
    <a href="#порядок-запуска">Порядок запуска</a> ·
    <a href="#архитектура">Архитектура</a> ·
    <a href="#прикладные-навыки">Навыки</a> ·
    <a href="DOCUMENTATION.md">Документация</a>
  </p>
</div>

## Назначение

Госпромпт AI обрабатывает персональные поручения через командную строку, локальный веб-интерфейс и Telegram. Пользователь может начать работу в одном канале и продолжить тот же диалог в другом. Очередь, история и учёт расхода ведутся в общей базе SQLite.

> **Государственная символика · 1991–1994.** 22 августа 1991 года Верховный Совет РСФСР постановил использовать бело-сине-красный флаг в качестве государственного. В 1994 году 22 августа было установлено как День Государственного флага Российской Федерации. [Президентская библиотека](https://www.prlib.ru/history/619167)

## Порядок запуска

**Требования.** Python 3.12+, `llama-server` и Docker для shell и MCP. Команды ниже рассчитаны на macOS и Linux. Выполняйте их из корня репозитория. [Полная инструкция, включая MCP, PowerShell и трассировку](DOCUMENTATION.md#полный-локальный-запуск)

| Шаг | Команда |
| --- | --- |
| Подготовить окружение и установить зависимости | [Настройка через uv или venv](DOCUMENTATION.md#1-установить-агент-и-litellm) |
| Скачать веса | [Скачивание GGUF в соседнюю папку `models` с проверкой SHA-256](DOCUMENTATION.md#2-скачать-qwen-и-запустить-модель-в-первом-терминале) |
| **Терминал 1** · запустить Qwen | `../llama.cpp/build/bin/llama-server -m ../models/qwen3-14b-abliterated/Qwen3-14B-abliterated.Q4_K_M.gguf --alias qwen3-14b-abliterated --host 127.0.0.1 --port 8080 --ctx-size 32768 --parallel 1 --n-gpu-layers all --flash-attn on --cache-type-k q8_0 --cache-type-v q8_0 --jinja` |
| **Терминал 2** · запустить шлюз | [Создайте ключ и запустите LiteLLM](DOCUMENTATION.md#3-запустить-litellm-во-втором-терминале) |
| **Терминал 3** · открыть веб-интерфейс | [Передайте тот же ключ агенту и запустите веб](DOCUMENTATION.md#4-проверить-ответ-и-открыть-веб-в-третьем-терминале) |

[Запуск окон из Docker в WSLg](DOCUMENTATION.md#6-открыть-окно-из-docker-в-wslg)

Веб-интерфейс доступен по адресу `http://127.0.0.1:8765`. По умолчанию используется Qwen3-14B Abliterated, GGUF Q4_K_M. [Файл модели](https://huggingface.co/mradermacher/Qwen3-14B-abliterated-GGUF/blob/main/Qwen3-14B-abliterated.Q4_K_M.gguf)

Агент передаёт модели текущую дату по часам сервера. Веб показывает ответы в Markdown. Под ответом модели видно, на сколько токенов изменился контекст, а полоса у поля ввода показывает текущее заполнение окна. Знак ≈ означает расчётную оценку.

Навыки показываются отдельными строками. Нажмите на треугольник рядом со статусом, чтобы раскрыть запрос и результат прямо в списке. **Enter** отправляет сообщение, **Shift+Enter** добавляет новую строку. В меню чатов можно удалить один диалог или все сразу. [Детали веб-интерфейса](DOCUMENTATION.md#веб-интерфейс-и-история)

<details>
<summary>Командная строка, Telegram и стендовые проверки</summary>

```sh
. ./.env.litellm
export AI_AGENT_GATEWAY_KEY="$LITELLM_MASTER_KEY"
./.venv/bin/python -m ai_agent --workspace . --interactive
./.venv/bin/python -m ai_agent --workspace . --chats
./.venv/bin/python -m ai_agent --workspace . --chat 1 "Продолжи диалог"
./.venv/bin/python -m ai_agent --workspace . --usage
./.venv/bin/python -m unittest discover -s tests -v
```

Замените `1` на ID нужного чата. Для Telegram установите `AI_AGENT_TELEGRAM_TOKEN` и `AI_AGENT_TELEGRAM_OWNER_ID`, затем запустите `./.venv/bin/python -m ai_agent --workspace . --telegram --chat 1`. Бот принимает сообщения от настроенного владельца в личном чате. Используйте одинаковые `--workspace`, `AI_AGENT_STATE_DIR` и параметры инструментов во всех каналах. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)

</details>

> **Москва · 1147.** Первое летописное упоминание Москвы связано со встречей Юрия Долгорукого и Святослава Ольговича. В 1990 году ансамбль Кремля и Красной площади включён в Список всемирного наследия. [Президентская библиотека](https://www.prlib.ru/history/1955256), [ЮНЕСКО](https://whc.unesco.org/en/list/545/), [панорама Кремля, Андрей Корзун](https://commons.wikimedia.org/wiki/File:Moscow_Kremlin_and_Bolshoy_Kamenny_Bridge_late_evening_01.JPG)

## Архитектура

```mermaid
flowchart LR
    CLI["CLI"] --> DB["SQLite · очередь, история и события"]
    Web["Веб · Markdown, контекст и навыки"] --> DB
    TG["Telegram"] --> DB
    DB --> Worker["Воркер выбранного интерфейса"]
    Worker --> Agent["Цикл агента"]
    Agent --> Gateway["GatewayClient"]
    Gateway --> Proxy["LiteLLM · 4000"]
    Proxy --> Model["llama.cpp · Qwen3-14B · 8080"]
    Agent --> Local["Файлы, календарь и напоминания"]
    Agent --> Docker["Docker · shell и MCP"]
    Agent --> Network["JRA, веб-поиск, УК РФ и умный дом"]
    Worker -->|Итог задачи и данные чата| DB
    Worker --> Trace["events.jsonl и опциональный OTLP"]
```

```mermaid
sequenceDiagram
    participant C as Веб / CLI / Telegram
    participant S as SQLite
    participant A as Воркер и агент
    participant M as LiteLLM → Qwen
    participant T as Инструмент
    C->>S: Добавить задачу с ID чата
    A->>S: Взять задачу и загрузить историю
    A->>M: Передать дату, контекст и инструменты
    loop Пока модель запрашивает инструменты
        M-->>A: tool_calls
        A->>T: Выполнить вызов
        T-->>A: Вернуть результат
        A->>S: Записать событие инструмента
        A->>M: Передать результат с tool_call_id
    end
    M-->>A: Ответ и расход токенов
    A->>S: Сохранить статус, ответ и расход
    C->>S: Получить итог задачи
```

По умолчанию окно контекста составляет 32 768 токенов. Генерация может использовать свободное место в окне. Агент сжимает старые реплики по мере заполнения окна и подбирает относящиеся к запросу обмены из памяти. [Карта модулей и правила доработки](DOCUMENTATION.md#карта-кода)

> **Санкт-Петербург · 1703.** Город основан при Петре I. В 1721 году Пётр принял императорский титул. Исторический центр Санкт-Петербурга и связанные с ним памятники внесены в Список всемирного наследия в 1990 году. [Президентская библиотека о Петербурге](https://www.prlib.ru/node/2116858), [о провозглашении Российской империи](https://www.prlib.ru/history/619684), [ЮНЕСКО](https://whc.unesco.org/en/list/540/), [Дворцовая площадь, Alexxx1979](https://commons.wikimedia.org/wiki/File:Saint_Petersburg_Palace_Square_Alexander_Column_IMG_6534_1280.jpg)

## Прикладные навыки

[Как добавить навык, справочники и инструменты](DOCUMENTATION.md#как-добавить-навык)

| Навык | Пример поручения |
| --- | --- |
| [Уголовный кодекс Российской Федерации](skills/uk-rf/SKILL.md) | «Найди статью УК РФ о необходимой обороне и приведи ссылку на текст». |
| [Календарь и результаты JRA](skills/jra-racing/SKILL.md) | «Покажи ближайшие скачки JRA», «Кто вошёл в тройку Japan Cup 2025?» или «Сохрани расписание за май 2026 года в `jra-may.ics`». |
| [Умный дом Яндекса](skills/yandex-smart-home/SKILL.md) | «Покажи устройства умного дома», «Включи лампу в спальне». |
| [Поиск в интернете](skills/web-search/SKILL.md) | «Найди документацию Python по zoneinfo, проверь источник и дай прямую ссылку». |
| [Встроенный календарь](skills/calendar/SKILL.md) | «Запиши в календарь встречу завтра с 15:00 до 16:00 по Москве». |
| [Напоминания](skills/reminders/SKILL.md) | «Напомни мне через минуту проверить отчёт». |

Для умного дома получите пользовательский OAuth-токен с правами `iot:view` и `iot:control`. В терминале запуска из корня проекта введите токен скрыто и запустите веб. [Получение токена](https://yandex.ru/dev/id/doc/ru/tokens/debug-token)

```bash
. ./.env.litellm
export AI_AGENT_GATEWAY_KEY="$LITELLM_MASTER_KEY"
read -rsp 'OAuth-токен Яндекса: ' AI_AGENT_YANDEX_HOME_TOKEN
printf '\n'
export AI_AGENT_YANDEX_HOME_TOKEN
./.venv/bin/python -m ai_agent --workspace . --web
```

Навыки доступны при запуске с `--workspace .` из корня проекта. Для чтения источников нужен интернет. Проверка JRA и веб-поиска без запуска модели:

```sh
./.venv/bin/python -m ai_agent.tools.jra_skill schedule --year 2026 --month 5 --grade G1
./.venv/bin/python -m ai_agent.tools.jra_skill result --name "Japan Cup" --year 2025
./.venv/bin/python -m ai_agent.tools.web_skill search "site:docs.python.org zoneinfo"
./.venv/bin/python -m ai_agent.tools.web_skill fetch "https://docs.python.org/3/library/zoneinfo.html"
```

Для поиска через несколько провайдеров установите `ddgs` командой `uv pip install --python .venv/bin/python 'ddgs>=9,<10'`. С DDGS навык сначала пробует Brave, Yahoo и Mojeek, затем расширенный набор провайдеров. Встроенный резерв использует первую страницу HTML-поиска DuckDuckGo. [Подробнее о навыках и параметрах](DOCUMENTATION.md#сетевые-навыки)

В веб-интерфейсе кнопка **Календарь** открывает события по дням и список напоминаний. Наступившее напоминание появляется над полем ввода и остаётся до отметки **Прочитано**. Можно создать событие или напоминание из CLI, веб-чата или Telegram и увидеть его в веб-интерфейсе того же workspace. [Порядок проверки](DOCUMENTATION.md#встроенный-календарь-и-напоминания)

> **Конституция · 1993.** 12 декабря 1993 года Конституция Российской Федерации принята всенародным голосованием. [Президентская библиотека](https://www.prlib.ru/history/619802)

## Материалы лабораторной работы

```mermaid
pie showData
    title Вес разделов задания, баллы
    "Ядро агента" : 30
    "Архитектура и harness" : 20
    "Прикладные навыки" : 10
```

На диаграмме указан вес критериев по заданию. Фактическое покрытие, ограничения и направления развития приведены в [документации проекта](DOCUMENTATION.md).

<div align="center">
  <img src="ai_agent/resources/web/images/Putin.png" alt="Портрет Владимира Путина из веб-интерфейса Госпромпт AI" width="176">
  <br><sub>Владимир Путин. Портрет из оформления веб-интерфейса.</sub>
</div>

- [Церемония вступления Владимира Путина в должность, 7 мая 2024 года](https://commons.wikimedia.org/wiki/File:Инаугурация_Владимира_Путина_—_04_(7_мая_2024).jpg) · Пресс-служба Президента РФ.
- [Россия на карте мира, ортографическая проекция](https://commons.wikimedia.org/wiki/File:Russian_Federation_(orthographic_projection).svg) · Ssolbergj.
- [Остров Ольхон и скала Шаманка, Вячеслав Аргенберг](https://commons.wikimedia.org/wiki/File:Baikal,_Cape_Burhan,_Shamanka_Rock,_Olkhon_Island,_Lake_Baikal,_Russia.jpg). Озеро Байкал включено в Список всемирного наследия в 1996 году. [ЮНЕСКО](https://whc.unesco.org/en/list/754/)
