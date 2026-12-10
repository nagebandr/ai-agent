import argparse
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from pprint import pprint
import re
from typing import Any, Optional
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid5
from bs4 import BeautifulSoup, Tag

SCHEDULE_URL_TEMPLATE = (
    "https://japanracing.jp/en/racing/schedule/graded/list/{year}.html"
)
RESULTS_POST_URL = "https://jra.jp/JRAEN/AP/kaisai/running"

MONTH_IDS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    "Origin": "https://jra.jp",
    "Referer": "https://jra.jp/JRAEN/",
}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(url: str, params: dict | None = None) -> BeautifulSoup:
    data = urlencode(params).encode("ascii") if params is not None else None
    request = Request(url, data=data, headers=DEFAULT_HEADERS)
    with build_opener(NoRedirects()).open(request, timeout=15) as response:
        html = response.read(4_000_001)
    if len(html) > 4_000_000:
        raise ValueError("Страница JRA превышает допустимый размер.")
    return BeautifulSoup(html, "html.parser")


def today_in_japan() -> date:
    return datetime.now(timezone(timedelta(hours=9))).date()


def _parse_date(date_str: str, year: int, fallback_month: int) -> date:
    """Парсит строку вида 'Jan. 4' или 'May 31' в объект datetime.date."""
    cleaned = date_str.replace(".", "").strip()
    match = re.search(r"([A-Za-z]{3})\s*(\d{1,2})", cleaned)
    if match:
        month_str, day_str = match.group(1).capitalize(), int(match.group(2))
        month = MONTH_IDS.get(month_str, fallback_month)
        return date(year, month, day_str)
    # Если указано только число
    day_match = re.search(r"(\d{1,2})", cleaned)
    if day_match:
        return date(year, fallback_month, int(day_match.group(1)))
    return date(year, fallback_month, 1)


def _parse_do_submit(href: str) -> Optional[dict[str, str]]:
    """
    Извлекает параметры из команды на открытие результата.
    Формат команды:javascript:doSubmit(sRaceY,sRaceMd,sRaceJoCd,sRaceKai,sRaceHi,sRaceNo,sDataKbn).
    Первые 2 параметра склеиваются в raceYmd, 7-й игнорируется.
    """
    match = re.search(r"doSubmit\(([^)]+)\)", href)
    if not match:
        return None
    args = [arg.strip().strip("'\"") for arg in match.group(1).split(",")]
    if len(args) < 6:
        return None
    return {
        "raceYmd": f"{args[0]}{args[1]}",
        "raceJoCd": args[2],
        "raceKai": args[3],
        "raceHi": args[4],
        "raceNo": args[5],
    }


def _process_race_name(name: str) -> str:
    """Переписывает название скачки в заголовочный регистр."""
    name = name.replace("\n", " ")
    if "(" in name:
        l = name[:name.index("(") - 1]
        r = name[name.index("(") - 1:]
    else:
        l, r = name, ""
    words = l.split()
    for i in range(len(words)):
        word = words[i]
        if word == "II":
            continue
        if word.lower() == word:
            continue
        words[i] = word.capitalize()
    return " ".join(words) + r


def _split_br(cell: Tag) -> tuple[str, str]:
    """Разделяет содержимое ячейки с <br/> на два значения."""
    parts = [
        p.strip() for p in cell.stripped_strings if p.strip() not in ("/", "-")
    ]
    if len(parts) >= 2:
        return parts[0], parts[1]
    elif len(parts) == 1:
        return parts[0], ""
    return "", ""


def get_schedule(
    year: Optional[int] = None,
    month: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    grade: Optional[str] = None,
    name_query: Optional[str] = None,
) -> list[dict[str, Any]]:
    """
    Загружает и фильтрует расписание грейдовых скачек за указанный год.
    Возвращает нативный список словарей Python.
    """
    if year is None:
        year = today_in_japan().year

    if type(year) is not int or not 2000 <= year <= 2100:
        raise ValueError("Укажите год от 2000 до 2100.")
    if month is not None and (type(month) is not int or not 1 <= month <= 12):
        raise ValueError("Укажите месяц от 1 до 12.")
    if date_from and date_to and date_from > date_to:
        raise ValueError("Начальная дата позже конечной.")

    url = SCHEDULE_URL_TEMPLATE.format(year=year)
    soup = _fetch(url)
    if not any(soup.find("li", id=month_name) for month_name in MONTH_IDS):
        raise ValueError("На странице JRA не найдено расписание.")
    races: list[dict[str, Any]] = []

    for month_name, month_num in MONTH_IDS.items():
        if month is not None and month != month_num:
            continue

        li_elem = soup.find("li", id=month_name)
        if not li_elem:
            continue

        table = li_elem.find("table")
        if not table:
            continue

        rows = table.find_all("tr")
        current_date: Optional[date] = None
        current_name: Optional[str] = None

        for row in rows:
            th_colspan = row.find("th", attrs={"colspan": True})
            if th_colspan:
                span = th_colspan.find("span")
                date_text = span.get_text(" ", strip=True) if span else th_colspan.get_text(" ", strip=True)
                current_date = _parse_date(date_text, year, month_num)

                a_tag = th_colspan.find("a")
                if a_tag:
                    current_name = a_tag.get_text(" ", strip=True)
                else:
                    # Если названия нет в <a>, берем весь текст кроме <span>
                    full_text = th_colspan.get_text(" ", strip=True)
                    current_name = re.sub(r"^[A-Za-z]{3}\.?\s+\d{1,2}\s*", "", full_text)
                    if span:
                        current_name = full_text.replace(date_text, "", 1).strip()
                continue

            tds = row.find_all("td")
            if len(tds) >= 6 and current_name and current_date:
                race_grade = tds[0].get_text(strip=True)
                racecourse = tds[1].get_text(strip=True)
                distance_surface = tds[2].get_text(strip=True)
                age_sex = tds[3].get_text(strip=True)
                prize_jpy = tds[4].get_text(strip=True)

                result_a = tds[5].find("a", href=True)
                result_params = (
                    _parse_do_submit(result_a["href"]) if result_a else None
                )

                # Применяем фильтры
                if date_from and current_date < date_from:
                    continue
                if date_to and current_date > date_to:
                    continue
                if grade and race_grade.upper() != grade.upper():
                    continue
                if name_query and name_query.lower() not in current_name.lower():
                    continue

                races.append(
                    {
                        "date": current_date,
                        "name": _process_race_name(current_name),
                        "grade": race_grade,
                        "racecourse": racecourse,
                        "distance_surface": distance_surface,
                        "age_sex": age_sex,
                        "prize_1st_jpy": prize_jpy,
                        "has_result": result_params is not None,
                        "result_params": result_params,
                    }
                )

    return races


def get_week_races(ref_date: Optional[date] = None, **filters) -> list[dict[str, Any]]:
    """
    Возвращает скачки текущей недели (с понедельника по воскресенье) относительно ref_date.
    Удобно для вопросов: 'Что было на этой неделе?' / 'Какие скачки на этих выходных?'.
    """
    if ref_date is None:
        ref_date = today_in_japan()
    start_of_week = ref_date - timedelta(days=ref_date.weekday())
    end_of_week = start_of_week + timedelta(days=6)

    years = {start_of_week.year, end_of_week.year}
    results = []
    for y in sorted(years):
        results.extend(
            get_schedule(year=y, date_from=start_of_week, date_to=end_of_week, **filters)
        )
    return results


def _split_horse_name(value):
    match = re.fullmatch(r"(.+?)\s*\(([A-Z]{2,3})\)", value)
    return (match[1].strip(), match[2]) if match else (value.strip(), "")


def _margin_parse(value):
    margins = {
        "NS": "Nose",
        "HD": "Head",
        "NK": "Neck",
        "DS": "Distance",
        "DH": "Dead Heat",
        "DQ&P": "Demoted",
        "DQ": "Disqualified",
        "S": "Scratched",
        "FF": "Fail to finish",
        "ER": "Excluded from running"
    }
    if value in margins:
        return margins[value]
    return value


def get_race_results(
    result_params: dict[str, str],
    top_n: Optional[int] = 3,
    include_pedigree: bool = False,
    include_corners: bool = False,
) -> list[dict[str, Any]]:
    """
    Запрашивает результаты конкретной скачки по словарю параметров result_params.
    Объединяет таблицу позиций и таблицу участников.
    По умолчанию фильтрует лишние поля и оставляет только top_n=3 для экономии контекста.
    """
    soup = _fetch(RESULTS_POST_URL, result_params)
    outer_pos = soup.find("table", class_="running")
    if not outer_pos:
        raise ValueError("На странице результатов JRA не найдена таблица заезда.")

    pos_table = outer_pos.find("table", class_="running")
    if not pos_table:
        raise ValueError("На странице результатов JRA отсутствует таблица финиша.")
    rows = [
        [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
        for row in pos_table.find_all("tr")[2:]
    ]
    rows = [cells for cells in rows if len(cells) >= 10]
    finishers = {_split_horse_name(cells[3])[0] for cells in rows}

    # Match participant rows by horse name because optional tables change their position.
    horse_details: dict[str, dict[str, str]] = {}
    for table in soup.find_all("table", class_="running"):
        if table is outer_pos or table is pos_table:
            continue
        for row in table.find_all("tr")[1:]:
            cells = row.find_all(["td", "th"], recursive=False)
            if len(cells) < 6:
                continue
            horse_name, _ = _split_horse_name(cells[1].get_text(" ", strip=True))
            if horse_name not in finishers:
                continue
            sire, dam = _split_br(cells[2])
            dams_sire, dams_dam = _split_br(cells[3])
            jockey, trainer = _split_br(cells[4])
            owner, breeder = _split_br(cells[5])

            horse_details[horse_name] = {
                "jockey": jockey,
                "trainer": trainer,
                "sire": sire,
                "dam": dam,
                "dams_sire": dams_sire,
                "dams_dam": dams_dam,
                "owner": owner,
                "breeder": breeder,
            }

    results: list[dict[str, Any]] = []
    for cells in rows:
        fp = cells[0]
        bk = cells[1]
        hs = cells[2]
        horse_name, country_code = _split_horse_name(cells[3])
        sex_age = cells[4]
        weight_kg = cells[5]

        # Первые 6 колонок и последние 4 колонки фиксированы, между ними — повороты (1c, 2c, ...)
        corners = [c for c in cells[6:-4] if c]
        finish_time = cells[-4]
        margin = _margin_parse(cells[-3])
        win_fav = cells[-2]
        win_odds = cells[-1]

        entry: dict[str, Any] = {
            "final_placement": fp,
            "starting_bracket": bk,
            "horse_number": hs,
            "horse_name": horse_name,
            "country_code": country_code,
            "sex/age": sex_age,
            "weight_kg": weight_kg,
            "finish_time": finish_time,
            "margin": margin,
            "rating_by_win_odds": win_fav,
            "win_odds": win_odds,
        }

        if include_corners:
            entry["placement_on_corners"] = corners

        details = horse_details.get(horse_name, {})
        if details:
            entry["jockey"] = details.get("jockey", "")
            entry["trainer"] = details.get("trainer", "")
            if include_pedigree:
                entry["sire"] = details.get("sire", "")
                entry["dam"] = details.get("dam", "")
                entry["dams_sire"] = details.get("dams_sire", "")
                entry["dams_dam"] = details.get("dams_dam", "")
                entry["owner"] = details.get("owner", "")
                entry["breeder"] = details.get("breeder", "")

        results.append(entry)
        if top_n is not None and top_n > 0 and len(results) >= top_n:
            break

    return results


def get_race_by_name(
    name_query: str,
    year: Optional[int] = None,
    top_n: Optional[int] = 3,
    include_pedigree: bool = False,
    include_corners: bool = False,
) -> list[dict[str, Any]]:
    """
    Ищет скачку по названию и году, и если у нее уже есть результаты — подгружает их.
    Удобно для вопросов: 'Кто победил в Japan Cup вчера / в прошлом году?'.
    """
    matched_races = get_schedule(year=year, name_query=name_query)
    for race in matched_races:
        if race["has_result"] and race["result_params"]:
            race["results"] = get_race_results(
                race["result_params"],
                top_n=top_n,
                include_pedigree=include_pedigree,
                include_corners=include_corners,
            )
        else:
            race["results"] = []
    return matched_races


def filtered_schedule(year=None, month=None, week_of=None, grade=None, name=None):
    if week_of is not None:
        if year is not None or month is not None:
            raise ValueError("Укажите либо week_of, либо год и месяц.")
        ref = today_in_japan() if week_of == "current" else date.fromisoformat(week_of)
        return get_week_races(ref, grade=grade, name_query=name)
    return get_schedule(year=year, month=month, grade=grade, name_query=name)


def _race_summary(race):
    day = race["date"]
    return {
        "date": day.isoformat(), "name": race["name"], "grade": race["grade"],
        "racecourse": race["racecourse"], "distance_surface": race["distance_surface"],
        "has_result": race["has_result"], "source": SCHEDULE_URL_TEMPLATE.format(year=day.year),
    }


def _page(rows, offset, limit):
    if type(offset) is not int or offset < 0:
        raise ValueError("Смещение должно быть целым числом от 0.")
    end = offset + limit
    return {"items": rows[offset:end], "next_offset": end if end < len(rows) else None}


def schedule_page(offset=0, **filters):
    page = _page([_race_summary(race) for race in filtered_schedule(**filters)], offset, 6)
    return {"today_in_japan": today_in_japan().isoformat(), **page}


def result_page(name, year=None, race_date=None, top=3, offset=0,
                include_pedigree=False, include_corners=False):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Укажите название скачки.")
    if type(top) is not int or top < 0:
        raise ValueError("Параметр top должен быть целым числом от 0.")
    day = date.fromisoformat(race_date) if race_date is not None else None
    if day is not None:
        if year is not None and year != day.year:
            raise ValueError("Год не совпадает с датой скачки.")
        year = day.year
    candidates = get_schedule(year=year, name_query=name.strip(), date_from=day, date_to=day)
    exact = [race for race in candidates if race["name"].casefold() == name.strip().casefold()]
    candidates = exact or candidates
    if len(candidates) != 1:
        return {
            "status": "ambiguous" if candidates else "not_found",
            **_page([_race_summary(race) for race in candidates], offset, 6),
        }
    race = candidates[0]
    if not race["has_result"]:
        return {"status": "unavailable", "race": _race_summary(race)}
    results = get_race_results(race["result_params"], top_n=top or None,
                               include_pedigree=include_pedigree, include_corners=include_corners)
    return {"status": "ok", "race": _race_summary(race), **_page(results, offset, 4)}


def tool_diagnostics(arguments, result, error):
    filters = {}
    for key in ("name", "year", "month", "week_of", "grade", "race_date", "top", "offset"):
        if key in arguments:
            value = arguments[key]
            filters[key] = value[:120] if isinstance(value, str) else value if type(value) is int else None

    details = {"filters": filters}
    if error:
        return {**details, "status": "error", "error_detail": result["error"][:300]}
    items = result.get("items", [])
    details.update(
        status=result.get("status", "ok" if items else "empty"),
        items=len(items),
        next_offset=result.get("next_offset"),
    )
    if "today_in_japan" in result:
        details["today_in_japan"] = result["today_in_japan"]
    races = [result["race"]] if "race" in result else items
    details["races"] = [
        {key: race[key] for key in ("name", "date", "has_result") if key in race}
        for race in races
    ]
    return details


def calendar_text(races: list[dict[str, Any]]) -> str:
    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace(
            "\n", "\\n"
        ).replace(",", "\\,").replace(";", "\\;")

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Gosprompt AI//JRA//EN"]
    for race in races:
        day = race["date"]
        name = race["name"]
        course = race["racecourse"]
        uid = uuid5(NAMESPACE_URL, f"jra/{day}/{name}/{course}")
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}@jra.gosprompt",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}",
            "SUMMARY:" + escape(f"[{race['grade']}] {name}"),
            "LOCATION:" + escape(course),
            "URL:" + SCHEDULE_URL_TEMPLATE.format(year=day.year),
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")

    folded = []
    for line in lines:
        part = ""
        size = 0
        for char in line:
            length = len(char.encode("utf-8"))
            if size + length > 75:
                folded.append(part)
                part, size = " ", 1
            part += char
            size += length
        folded.append(part)
    return "\r\n".join(folded) + "\r\n"


def export_to_ics(races: list[dict[str, Any]], filepath: str) -> str:
    content = calendar_text(races)
    with Path(filepath).open("x", encoding="utf-8", newline="") as stream:
        stream.write(content)
    return filepath


def main() -> None:
    parser = argparse.ArgumentParser(
        description="JRA Graded Races Scraper & Skill CLI"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Команда schedule
    sched_parser = subparsers.add_parser(
        "schedule", help="Получить расписание скачек"
    )
    sched_parser.add_argument(
        "--year", type=int, default=today_in_japan().year, help="Год (20XX)"
    )
    sched_parser.add_argument(
        "--month", type=int, default=None, help="Номер месяца (1-12)"
    )
    sched_parser.add_argument(
        "--grade", type=str, default=None, help="Фильтр по грейду (G1, G2, G3)"
    )
    sched_parser.add_argument(
        "--name", type=str, default=None, help="Поиск по названию скачки"
    )
    sched_parser.add_argument(
        "--ics", type=str, default=None, help="Путь для сохранения .ics файла"
    )

    # Команда week
    week_parser = subparsers.add_parser(
        "week", help="Скачки на текущей/указанной неделе"
    )
    week_parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Опорная дата YYYY-MM-DD (по умолчанию сегодня)",
    )
    week_parser.add_argument(
        "--with-results",
        action="store_true",
        help="Сразу подгрузить результаты прошедших скачек",
    )

    # Команда result
    res_parser = subparsers.add_parser(
        "result", help="Найти скачку и получить результаты"
    )
    res_parser.add_argument(
        "--name",
        type=str,
        required=True,
        help="Название скачки (например, 'Japan Cup')",
    )
    res_parser.add_argument(
        "--year", type=int, default=today_in_japan().year, help="Год проведения"
    )
    res_parser.add_argument(
        "--top",
        type=int,
        default=3,
        help="Сколько первых мест вернуть (0 = все)",
    )
    res_parser.add_argument(
        "--pedigree",
        action="store_true",
        help="Включить родословную, владельца и заводчика",
    )
    res_parser.add_argument(
        "--corners",
        action="store_true",
        help="Включить позиции прохождения поворотов",
    )

    args = parser.parse_args()

    if args.command == "schedule":
        data = get_schedule(
            year=args.year,
            month=args.month,
            grade=args.grade,
            name_query=args.name,
        )
        if args.ics:
            if not data:
                sched_parser.error("По выбранным условиям скачек нет.")
            if Path(args.ics).suffix.lower() != ".ics":
                sched_parser.error("Укажите путь к новому файлу .ics.")
            try:
                export_to_ics(data, args.ics)
            except OSError as exc:
                sched_parser.error(str(exc))
        pprint(data, sort_dicts=False)

    elif args.command == "week":
        ref = date.fromisoformat(args.date) if args.date else today_in_japan()
        data = get_week_races(ref_date=ref)
        if args.with_results:
            for r in data:
                if r["has_result"] and r["result_params"]:
                    r["results"] = get_race_results(r["result_params"], top_n=3)
        pprint(data, sort_dicts=False)

    elif args.command == "result":
        top_n = None if args.top == 0 else args.top
        data = get_race_by_name(
            name_query=args.name,
            year=args.year,
            top_n=top_n,
            include_pedigree=args.pedigree,
            include_corners=args.corners,
        )
        pprint(data, sort_dicts=False)


if __name__ == "__main__":
    main()
