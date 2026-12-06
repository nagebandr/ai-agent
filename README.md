# Госпромпт AI

![ГОСПРОМПТ — карта России в цветах триколора](./ai_agent/logo.png)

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
| Подготовить окружение | `python3 -m venv .venv` |
| Установить зависимости | `./.venv/bin/python -m pip install -e . 'litellm[proxy]'` |
| **Терминал 1** · запустить GigaChat | `llama-server -hf ai-sage/GigaChat3-10B-A1.8B-GGUF:Q6_K --alias gigachat-lightning --host 127.0.0.1 --port 8080 --ctx-size 4096 --jinja` |
| **Терминал 2** · запустить шлюз | `./.venv/bin/litellm --config litellm.yaml --host 127.0.0.1 --port 4000` |
| **Терминал 3** · открыть веб-интерфейс | `./.venv/bin/python -m ai_agent --workspace . --web` |

Веб-интерфейс доступен по адресу `http://127.0.0.1:8765`. Первый запуск модели загружает веса Q6_K. [Карточка модели](https://huggingface.co/ai-sage/GigaChat3-10B-A1.8B-GGUF)

<details>
<summary>Командная строка, Telegram и стендовые проверки</summary>

```sh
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
    CLI["CLI"] --> DB["SQLite<br/>очередь и память"]
    Web["Веб"] --> DB
    TG["Telegram"] --> DB
    DB --> Agent["Ядро агента"]
    Agent --> Proxy["LiteLLM Proxy"]
    Proxy --> Model["Языковая модель"]
    Agent --> Skills["Файлы и навыки"]
    Agent --> Docker["Docker<br/>shell и MCP"]
    Agent --> Trace["JSONL и OTLP/HTTP"]
    Agent -->|ответ и история| DB
    classDef client fill:#eaf2fd,stroke:#214a89,color:#142643
    classDef core fill:#f9eeee,stroke:#a82332,color:#142643
    class CLI,Web,TG client
    class Agent,Proxy core
```

```mermaid
sequenceDiagram
    participant C as Интерфейс
    participant S as SQLite
    participant A as Агент
    participant M as LiteLLM Proxy
    participant T as Инструмент
    C->>S: Поставить запрос в очередь
    S->>A: Передать запрос и историю чата
    A->>M: Отправить контекст и схемы инструментов
    loop Пока модель запрашивает инструмент
        M-->>A: tool_calls
        A->>T: Выполнить вызов
        T-->>A: Результат
        A->>M: Результат с tool_call_id
    end
    M-->>A: Итоговый ответ
    A->>S: Сохранить ответ и обновить историю
    S-->>C: Выдать результат
```

Старые реплики сжимаются через модель, а релевантные обмены отбираются векторным поиском. Системные инструкции, вложенные `AGENTS.md` и метаданные `SKILL.md` добавляются к контексту рабочей папки. [Карта модулей и правила доработки](DOCUMENTATION.md#карта-кода)

> **Санкт-Петербург · 1703.** Город основан при Петре I. В 1721 году Пётр принял императорский титул. Исторический центр Санкт-Петербурга и связанные с ним памятники внесены в Список всемирного наследия в 1990 году. [Президентская библиотека о Петербурге](https://www.prlib.ru/node/2116858), [о провозглашении Российской империи](https://www.prlib.ru/history/619684), [ЮНЕСКО](https://whc.unesco.org/en/list/540/), [Дворцовая площадь, Alexxx1979](https://commons.wikimedia.org/wiki/File:Saint_Petersburg_Palace_Square_Alexander_Column_IMG_6534_1280.jpg)

## Прикладные навыки

| Навык | Пример поручения |
| --- | --- |
| [Уголовный кодекс Российской Федерации](skills/uk-rf/SKILL.md) | «Найди статью УК РФ о необходимой обороне и приведи ссылку на текст». |
| [Календарь и результаты JRA](skills/jra-racing/SKILL.md) | «Покажи ближайшие скачки JRA», «Кто вошёл в тройку Japan Cup 2025?» или «Сохрани расписание за май 2026 года в `jra-may.ics`». |
| [Поиск в интернете](skills/web-search/SKILL.md) | «Найди документацию Python по zoneinfo, проверь источник и дай прямую ссылку». |
| [Встроенный календарь](skills/calendar/SKILL.md) | «Запиши в календарь встречу завтра с 15:00 до 16:00 по Москве». |
| [Напоминания](skills/reminders/SKILL.md) | «Напомни мне через минуту проверить отчёт». |

Навыки доступны при запуске с `--workspace .` из корня проекта. Для чтения источников нужен интернет. Проверка JRA и веб-поиска без запуска модели:

```sh
./.venv/bin/python -m ai_agent.jra_skill schedule --year 2026 --month 5 --grade G1
./.venv/bin/python -m ai_agent.jra_skill result --name "Japan Cup" --year 2025
./.venv/bin/python -m ai_agent.web_skill search "site:docs.python.org zoneinfo"
./.venv/bin/python -m ai_agent.web_skill fetch "https://docs.python.org/3/library/zoneinfo.html"
```

Для выбора дополнительных поисковых сервисов или последующих страниц выдачи установите `ddgs` в окружение агента: `./.venv/bin/python -m pip install 'ddgs>=9,<10'`. Без него используется первая страница DuckDuckGo. [Подробнее о навыках и параметрах](DOCUMENTATION.md#сетевые-навыки)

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
  <img src="ai_agent/Putin.png" alt="Портрет Владимира Путина из веб-интерфейса Госпромпт AI" width="176">
  <br><sub>Владимир Путин. Портрет из оформления веб-интерфейса.</sub>
</div>

- [Церемония вступления Владимира Путина в должность, 7 мая 2024 года](https://commons.wikimedia.org/wiki/File:Инаугурация_Владимира_Путина_—_04_(7_мая_2024).jpg) · Пресс-служба Президента РФ.
- [Россия на карте мира, ортографическая проекция](https://commons.wikimedia.org/wiki/File:Russian_Federation_(orthographic_projection).svg) · Ssolbergj.
- [Остров Ольхон и скала Шаманка, Вячеслав Аргенберг](https://commons.wikimedia.org/wiki/File:Baikal,_Cape_Burhan,_Shamanka_Rock,_Olkhon_Island,_Lake_Baikal,_Russia.jpg). Озеро Байкал включено в Список всемирного наследия в 1996 году. [ЮНЕСКО](https://whc.unesco.org/en/list/754/)
