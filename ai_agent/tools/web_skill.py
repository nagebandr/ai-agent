"""Public web search and bounded extraction for the web-search skill."""

import argparse
import ipaddress
import json
import re
import socket
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

SEARCH_URL = "https://html.duckduckgo.com/html/"
PREFERRED_SEARCH_BACKENDS = "brave,yahoo,mojeek"
TIME_LIMITS = ("d", "w", "m", "y")
FORMATS = ("text_markdown", "text_plain", "text_rich", "text")
REDIRECTS = {301, 302, 303, 307, 308}
MAX_PAGE_BYTES = 2_000_000


class PageStatusError(ValueError):
    def __init__(self, status):
        super().__init__(f"Сайт вернул HTTP {status}.")
        self.status = status


def _public_target(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("http", "https") or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
    ):
        raise ValueError("Укажите публичный HTTP(S)-адрес без учётных данных.")
    port = 443 if parsed.scheme == "https" else 80
    if parsed.port not in (port, None):
        raise ValueError("Разрешены стандартные порты HTTP и HTTPS.")
    host = parsed.hostname.encode("idna").decode("ascii")
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    public = []
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise ValueError("Локальные и специальные сетевые адреса недоступны.")
        if str(ip) not in public:
            public.append(str(ip))
    if not public:
        raise ValueError("Не удалось определить публичный адрес.")
    return parsed, host, port, public


def _connect_public(addresses, port, timeout, source_address):
    last_error = OSError("Не удалось подключиться к публичному адресу.")
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout, source_address)
        except OSError as error:
            last_error = error
    raise last_error


def _read_page(url):
    for _ in range(5):
        parsed, host, port, addresses = _public_target(url)
        connection_type = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
        connection = connection_type(host, port, timeout=8)
        # Keep Host and TLS verification against the original hostname, with no second DNS lookup.
        connection._create_connection = (
            lambda _address, timeout, source: _connect_public(addresses, port, timeout, source)
        )
        try:
            path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
            if parsed.query:
                path += "?" + quote(parsed.query, safe="!$&'()*+,;=:/?@%~-._")
            connection.request("GET", path, headers={
                "User-Agent": "Mozilla/5.0 (compatible; GosPrompt/0.1)",
                "Accept": "text/html, application/xhtml+xml, text/plain",
            })
            with connection.getresponse() as response:
                if response.status in REDIRECTS and response.getheader("Location"):
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status != 200:
                    raise PageStatusError(response.status)
                mime = response.headers.get_content_type()
                if mime not in {"text/html", "application/xhtml+xml", "text/plain"}:
                    raise ValueError("Поддерживаются HTML и обычный текст.")
                content = response.read(MAX_PAGE_BYTES + 1)
                if len(content) > MAX_PAGE_BYTES:
                    raise ValueError("Страница превышает допустимый размер.")
                return url, content, mime, response.headers.get_content_charset()
        except HTTPException as error:
            raise ValueError("Не удалось прочитать HTTP-ответ сайта.") from error
        finally:
            connection.close()
    raise ValueError("Слишком много перенаправлений.")


def _duckduckgo(query, region, timelimit, safesearch, max_results, page):
    if page != 1:
        raise ValueError("Для следующих страниц выдачи установите ddgs.")
    params = {"q": query, "kl": region, "kp": {"on": "1", "moderate": "-1", "off": "-2"}[safesearch]}
    if timelimit:
        params["df"] = timelimit
    try:
        _, html, _, charset = _read_page(SEARCH_URL + "?" + urlencode(params))
    except PageStatusError as error:
        if error.status != 202:
            raise
        raise ValueError(
            "DuckDuckGo вернул HTTP 202 вместо поисковой выдачи."
        ) from error
    soup = BeautifulSoup(html, "html.parser", from_encoding=charset)
    results = []
    for row in soup.select(".result"):
        title = row.select_one(".result__a")
        if not title or not title.get("href"):
            continue
        href = urljoin(SEARCH_URL, title["href"])
        parsed = urlsplit(href)
        if parsed.hostname in {"duckduckgo.com", "html.duckduckgo.com"} and parsed.path == "/l/":
            href = parse_qs(parsed.query).get("uddg", [""])[0]
        snippet = row.select_one(".result__snippet")
        results.append({
            "title": title.get_text(" ", strip=True), "href": href,
            "body": snippet.get_text(" ", strip=True) if snippet else "",
        })
        if len(results) >= max_results:
            break
    if not results and not soup.select_one(".no-results, .result--no-result"):
        raise ValueError("DuckDuckGo не предоставил поисковую выдачу.")
    return results


class SearchInputError(ValueError):
    """The search settings were rejected before calling a provider."""


def _search_duckduckgo(attempts, query, region, timelimit, safesearch, max_results, page):
    attempt = {"engine": "html", "route": "duckduckgo"}
    attempts.append(attempt)
    try:
        rows = _duckduckgo(query, region, timelimit, safesearch, max_results, page)
    except (OSError, ValueError) as error:
        attempt.update(status="error", error=type(error).__name__)
        http_error = error if isinstance(error, PageStatusError) else error.__cause__
        if isinstance(http_error, PageStatusError):
            attempt["http_status"] = http_error.status
        raise
    results = _search_results(rows, max_results)
    attempt.update(status="ok" if results else "empty", results=len(results))
    return results


def search_web(query, max_results=5, backend="auto", region="ru-ru",
               safesearch="moderate", timelimit=None, page=1, *, diagnostics=None):
    if diagnostics is None:
        diagnostics = {}
    settings = {
        "backend": backend, "region": region, "safesearch": safesearch,
        "timelimit": timelimit, "page": page, "max_results": max_results,
    }
    diagnostics["parameters"] = {
        key: value if value is None or type(value) in (int, bool) or (
            isinstance(value, str) and re.fullmatch(r"[a-zA-Z, _-]{0,80}", value)
        ) else "<invalid>" for key, value in settings.items()
    }
    diagnostics["query_length"] = len(query) if isinstance(query, str) else None
    attempts = diagnostics.setdefault("attempts", [])
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        raise SearchInputError("Поисковый запрос должен содержать от 1 до 300 символов.")
    if type(max_results) is not int or not 1 <= max_results <= 8:
        raise SearchInputError("Укажите от 1 до 8 результатов.")
    if type(page) is not int or not 1 <= page <= 10:
        raise SearchInputError("Укажите страницу от 1 до 10.")
    if safesearch not in ("on", "moderate", "off") or timelimit not in (None, *TIME_LIMITS):
        raise SearchInputError("Некорректный фильтр поиска.")
    if isinstance(region, str):
        normalized_region = region.strip().lower().replace("_", "-")
        if normalized_region == "ru":
            normalized_region = "ru-ru"
    else:
        normalized_region = ""
    if not re.fullmatch(r"[a-z]{2}-[a-z]{2}", normalized_region):
        raise SearchInputError("Регион задаётся в формате ru-ru или us-en.")
    if normalized_region != region:
        diagnostics["effective_region"] = normalized_region
    region = normalized_region
    if not isinstance(backend, str) or not re.fullmatch(r"[a-z]+(?:,[a-z]+)*", backend):
        raise SearchInputError("Некорректное название поискового сервиса.")

    query = query.strip()
    try:
        from ddgs import DDGS
        from ddgs.exceptions import DDGSException
    except ImportError:
        if backend not in ("auto", "duckduckgo"):
            raise SearchInputError("Для выбора поискового сервиса установите ddgs.") from None
        return _search_duckduckgo(attempts, query, region, timelimit, safesearch, max_results, page)

    search = DDGS(timeout=8)
    backends = (PREFERRED_SEARCH_BACKENDS, "auto") if backend == "auto" else (backend,)
    failures = []
    for candidate in backends:
        attempt = {"route": candidate, "engine": "ddgs"}
        attempts.append(attempt)
        try:
            rows = search.text(query, region=region, safesearch=safesearch, timelimit=timelimit,
                               max_results=max_results, page=page, backend=candidate)
        except DDGSException as error:
            attempt.update(status="error", error=type(error).__name__)
            failures.append(f"{candidate}: {error}")
        else:
            if results := _search_results(rows, max_results):
                attempt.update(status="ok", results=len(results))
                return results
            attempt["status"] = "empty"
            failures.append(f"{candidate}: нет результатов с публичными ссылками")

    if backend in ("auto", "duckduckgo") and page == 1:
        try:
            return _search_duckduckgo(attempts, query, region, timelimit, safesearch, max_results, page)
        except (OSError, ValueError) as error:
            failures.append(f"резервный DuckDuckGo: {error}")
    raise ValueError("Поиск не вернул выдачу: " + "; ".join(failures))


def _search_results(rows, max_results):
    results = []
    seen = set()
    for row in rows:
        href = row.get("href", "").strip()
        if href in seen or not href.startswith(("https://", "http://")) or len(href) > 512:
            continue
        seen.add(href)
        results.append({
            "href": href, "title": row.get("title", "").strip()[:140],
            "body": row.get("body", "").strip()[:180],
        })
    return results[:max_results]


def _page_text(content, mime, charset, fmt):
    if mime == "text/plain" or fmt == "text":
        try:
            return content.decode(charset or "utf-8", errors="replace").strip()
        except LookupError:
            return content.decode("utf-8", errors="replace").strip()

    soup = BeautifulSoup(content, "html.parser", from_encoding=charset)
    for tag in soup.select("script, style, nav, footer, noscript, template"):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    if fmt == "text_markdown":
        for heading in root.find_all(re.compile("^h[1-6]$")):
            heading.string = "#" * int(heading.name[1]) + " " + heading.get_text(" ", strip=True)
        for item in root.find_all("li"):
            if not item.find("li"):
                item.string = "- " + item.get_text(" ", strip=True)
    return root.get_text(" ", strip=True) if fmt == "text_plain" else root.get_text("\n", strip=True)


def fetch_page_content(url, fmt="text_markdown", max_chars=1000, offset=0):
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("Укажите URL длиной до 2048 символов.")
    if fmt not in FORMATS or type(max_chars) is not int or not 1 <= max_chars <= 1200:
        raise ValueError("Укажите поддерживаемый формат и лимит от 1 до 1200 символов.")
    if type(offset) is not int or offset < 0:
        raise ValueError("Смещение должно быть целым числом от 0.")
    final_url, content, mime, charset = _read_page(url)
    text = _page_text(content, mime, charset, fmt)
    if not text:
        raise ValueError("На странице не найдено текста.")
    end = offset + max_chars
    return {"url": final_url, "format": fmt, "content": text[offset:end],
            "next_offset": end if end < len(text) else None, "error": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    search = subparsers.add_parser("search")
    search.add_argument("query")
    search.add_argument("--max-results", type=int, default=5)
    search.add_argument("--backend", default="auto")
    search.add_argument("--region", default="ru-ru")
    search.add_argument("--timelimit", choices=TIME_LIMITS)
    search.add_argument("--page", type=int, default=1)
    fetch = subparsers.add_parser("fetch")
    fetch.add_argument("url")
    fetch.add_argument("--fmt", choices=FORMATS, default="text_markdown")
    fetch.add_argument("--max-chars", type=int, default=1000)
    fetch.add_argument("--offset", type=int, default=0)
    args = vars(parser.parse_args())
    command = args.pop("command")
    try:
        result = search_web(**args) if command == "search" else fetch_page_content(**args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка веб-поиска: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
