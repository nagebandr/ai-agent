"""
Инструменты для веб-поиска и извлечения контента страниц на базе `ddgs`.
"""

from dataclasses import asdict, dataclass
import json
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ddgs import DDGS


@dataclass
class SearchResult:
    title: str
    href: str
    body: str

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


@dataclass
class PageContent:
    url: str
    content: str
    format: str
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def search_web(
    query: str,
    max_results: Optional[int] = 5,
    backend: str = "auto",
    region: str = "us-en",
    safesearch: str = "moderate",
    timelimit: Optional[str] = None,
    page: int = 1,
) -> List[Dict[str, str]]:
    """
    Выполняет метапоиск в Интернете через DDGS.text.

    :param query: Поисковый запрос (поддерживает операторы site:, filetype: и др.)
    :param max_results: Максимальное количество результатов (по умолчанию 5)
    :param backend: Движки ('auto', 'google', 'bing', 'brave', 'duckduckgo', 'yandex', 'wikipedia' и т.д.)
    :param region: Регион поиска ('us-en', 'ru-ru', 'uk-en', 'wt-wt' и др.)
    :param safesearch: Уровень фильтрации ('on', 'moderate', 'off')
    :param timelimit: Ограничение по времени ('d' - день, 'w' - неделя, 'm' - месяц, 'y' - год)
    :param page: Номер страницы результатов
    :return: Список словарей [{'title': ..., 'href': ..., 'body': ...}]
    """
    results: List[Dict[str, str]] = []
    try:
        with DDGS() as ddgs_client:
            raw_results = ddgs_client.text(
                query=query,
                region=region,
                safesearch=safesearch,
                timelimit=timelimit,
                max_results=max_results,
                page=page,
                backend=backend,
            )
            for item in raw_results:
                results.append(
                    SearchResult(
                        title=item.get("title", "").strip(),
                        href=item.get("href", "").strip(),
                        body=item.get("body", "").strip(),
                    ).to_dict()
                )
    except Exception as exc:
        results.append(
            SearchResult(
                title="Ошибка поиска",
                href="",
                body=f"Не удалось выполнить поиск: {exc}",
            ).to_dict()
        )
    return results


def fetch_page_content(
    url: str,
    fmt: str = "text_markdown",
    max_chars: int = 12000,
) -> Dict[str, Any]:
    """
    Извлекает контент веб-страницы через DDGS.extract в заданном формате (по умолчанию Markdown).

    :param url: URL целевой страницы
    :param fmt: Формат ('text_markdown', 'text_plain', 'text_rich', 'text')
    :param max_chars: Лимит символов для предотвращения переполнения контекста
    :return: Словарь {'url': ..., 'content': ..., 'format': ..., 'error': ...}
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return PageContent(
            url=url,
            content="",
            format=fmt,
            error="Неверная схема URL. Поддерживаются только http:// и https://.",
        ).to_dict()

    try:
        with DDGS() as ddgs_client:
            extracted = ddgs_client.extract(url=url, fmt=fmt)
            raw_content = extracted.get("content", "")

            if isinstance(raw_content, bytes):
                text_content = raw_content.decode("utf-8", errors="replace")
            else:
                text_content = str(raw_content)

            text_content = text_content.strip()

            if len(text_content) > max_chars:
                text_content = (
                    text_content[:max_chars]
                    + "\n\n[...Контент обрезан по лимиту символов...]"
                )

            return PageContent(
                url=extracted.get("url", url),
                content=text_content,
                format=fmt,
                error=None,
            ).to_dict()

    except Exception as exc:
        return PageContent(
            url=url,
            content="",
            format=fmt,
            error=f"Ошибка извлечения: {exc}",
        ).to_dict()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Инструмент для поиска и извлечения информации из Интернета (ddgs)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Search CLI
    search_p = subparsers.add_parser("search", help="Искать в Интернете")
    search_p.add_argument("query", type=str, help="Поисковый запрос")
    search_p.add_argument("--max-results", type=int, default=5, help="Максимальное количество результатов")
    search_p.add_argument("--backend", type=str, default="auto", help="Поисковые движки")
    search_p.add_argument("--region", type=str, default="us-en", help="Регион поиска")
    search_p.add_argument(
        "--timelimit",
        type=str,
        default=None,
        choices=["d", "w", "m", "y"],
        help="Ограничение по времени: d (день), w (неделя), m (месяц), y (год)",
    )
    search_p.add_argument("--page", type=int, default=1, help="Номер страницы")

    # Fetch CLI
    fetch_p = subparsers.add_parser("fetch", help="Извлечение содержимого веб-страницы")
    fetch_p.add_argument("url", type=str, help="Целевая URL")
    fetch_p.add_argument(
        "--fmt",
        type=str,
        default="text_markdown",
        choices=["text_markdown", "text_plain", "text_rich", "text"],
        help="Формат извлечения",
    )
    fetch_p.add_argument("--max-chars", type=int, default=10000, help="Максимальный лимит символов")

    args = parser.parse_args()

    if args.command == "search":
        res = search_web(
            query=args.query,
            max_results=args.max_results,
            backend=args.backend,
            region=args.region,
            timelimit=args.timelimit,
            page=args.page,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.command == "fetch":
        res = fetch_page_content(url=args.url, fmt=args.fmt, max_chars=args.max_chars)
        print(json.dumps(res, ensure_ascii=False, indent=2))