"""Read-only search across public editions of the Russian Criminal Code."""

import re
from datetime import date
from functools import cached_property
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CONSULTANT_INDEX = "https://www.consultant.ru/document/cons_doc_LAW_10699/"
BUKVA_INDEX = "https://aibukva.ru/docs/kodeks-63-fz"
KLERK_ARTICLES = "https://klerk.systems/docs/uk_rf/article/"
OFFICIAL_PORTAL = "https://pravo.gov.ru/"
MAX_HTML_BYTES = 4_000_000
PAGE_CHARS = 900
MAX_RESULTS = 5
TIMEOUT_SECONDS = 8
MAX_TITLE_CHARS = 180

CONSULTANT_ARTICLE_LINK = re.compile(r"/document/cons_doc_LAW_10699/[a-f0-9]{40}/")
BUKVA_ARTICLE_LINK = re.compile(r"/docs/kodeks-63-fz/statya-[0-9]+(?:-[0-9]+)*/?")
ARTICLE_TITLE = re.compile(r"(?:УК РФ[, ]+)?Статья\s+(\d+(?:\.\d+)*)\.?\s+(\S.*)", re.I)
ARTICLE_NUMBER = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3})*")
ARTICLE_MENTION = re.compile(r"\bст(?:ать\w*|\.)\s*([0-9]{1,3}(?:\.[0-9]{1,3})*)\b", re.I)
ARTICLE_QUERY = re.compile(r"(?:(?:статья|ст\.)\s*)?(\d+(?:\.\d+)*)(?:\s*УК РФ)?", re.I)
EDITION = re.compile(r"(?:ред\. от|редакция от)\s*(\d{2}\.\d{2}\.\d{4})", re.I)
BLOCKS = {"article", "br", "button", "dd", "div", "dt", "footer", "h1", "h2",
          "h3", "h4", "header", "li", "main", "nav", "p", "section", "td", "ul"}


SOURCE_ERRORS = (OSError, ValueError, LookupError)
STOP_WORDS = {"ук", "рф", "статья", "по", "и", "в", "за", "что", "какая", "грозит"}
# Extend everyday search terms with their legal equivalents across the whole index.
LEGAL_SYNONYMS = {
    "торгов": "сбыт",
    "продаж": "сбыт",
    "продав": "сбыт",
    "самооборон": "оборон",
}
ARTICLE_END = (
    "Открыть полный текст документа", "Ст. ", "Комментарии к статье",
    "Контактная информация", "← Предыдущая", "Следующая →", "Не нашли ответ?",
)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LegalPage(HTMLParser):
    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.links = []
        self.href = None
        self.label = []
        self.hidden = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "script", "style", "noscript"}:
            self.hidden = self.hidden or tag
        if self.hidden:
            return
        if tag in BLOCKS:
            self.text.append("\n")
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden == tag:
                self.hidden = None
            return
        if tag in BLOCKS:
            self.text.append("\n")
        if tag == "a":
            if self.href:
                self.links.append((self.href, clean("".join(self.label))))
            self.href = None

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)
            if self.href:
                self.label.append(data)

    @property
    def lines(self):
        return [line for raw in "".join(self.text).splitlines() if (line := clean(raw))]


def clean(text: str) -> str:
    return " ".join(text.split())


def words(text: str) -> set[str]:
    return set(re.findall(r"[а-яa-z0-9]+", text.casefold().replace("ё", "е")))


def fetch(url: str) -> LegalPage:
    # The tool never accepts an arbitrary URL or follows third-party redirects.
    request = Request(url, headers={"User-Agent": "ai-agent/0.1", "Accept": "text/html"})
    with build_opener(NoRedirects()).open(request, timeout=TIMEOUT_SECONDS) as response:
        payload = response.read(MAX_HTML_BYTES + 1)
        encoding = response.headers.get_content_charset() or "utf-8"
    if len(payload) > MAX_HTML_BYTES:
        raise ValueError("Источник УК РФ вернул слишком большую страницу.")
    return LegalPage(payload.decode(encoding))


def search_terms(query: str) -> set[str]:
    terms = words(query) - STOP_WORDS
    return terms | {
        equivalent for prefix, equivalent in LEGAL_SYNONYMS.items()
        if any(term.startswith(prefix) for term in terms)
    }


def word_score(query: str, title: str) -> int:
    if query == title:
        return 3
    if min(len(query), len(title)) >= 5 and query[:5] == title[:5]:
        return 2
    return 0


def read_index(url: str, link_pattern: re.Pattern) -> dict[str, dict]:
    entries = {}
    hostname = urlsplit(url).netloc
    for href, title in fetch(url).links:
        match = ARTICLE_TITLE.fullmatch(title)
        target = urlsplit(urljoin(url, href))
        if not match or target.scheme != "https" or target.netloc != hostname:
            continue
        if link_pattern.fullmatch(target.path):
            entries[match[1]] = {
                "article": match[1], "title": title, "url": f"https://{hostname}{target.path}",
            }
    if not entries:
        raise ValueError("Оглавление не распознано.")
    return entries


def read_article(url: str, number: str) -> dict:
    lines = fetch(url).lines
    headings = [
        (i, line) for i, line in enumerate(lines)
        if (title := ARTICLE_TITLE.fullmatch(line)) and title[1] == number
    ]
    if not headings or not any("63-ФЗ" in line for line in lines):
        raise ValueError("Источник не подтвердил номер статьи и кодекса.")
    # Some mirrors repeat the article heading in their table of contents.
    index, title = headings[-1]
    preamble = lines[:index]
    revisions = [match[1] for line in preamble if (match := EDITION.search(line))]
    if not revisions:
        raise ValueError("Источник не указал редакцию УК РФ.")
    paragraphs = []
    for line in lines[index + 1:]:
        if ARTICLE_TITLE.fullmatch(line) or line.startswith(ARTICLE_END):
            break
        paragraphs.append(line)
    if not paragraphs:
        raise ValueError("Источник не вернул текст статьи.")
    return {
        "article": number, "title": title, "url": url, "revision": revisions[-1],
        "pending_changes": any("не вступившими в силу" in line for line in preamble),
        "retrieved_on": date.today().isoformat(), "text": "\n".join(paragraphs),
    }


class CriminalCode:
    def __init__(self):
        self.articles = {}

    @cached_property
    def consultant_index(self) -> dict | None:
        try:
            return read_index(CONSULTANT_INDEX, CONSULTANT_ARTICLE_LINK)
        except SOURCE_ERRORS:
            return None

    @cached_property
    def mirror_index(self) -> dict | None:
        try:
            return read_index(BUKVA_INDEX, BUKVA_ARTICLE_LINK)
        except SOURCE_ERRORS:
            return None

    def search(self, query: str) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > 120:
            raise ValueError("Укажите номер статьи или короткую тему до 120 символов.")
        query = clean(query)
        number = ARTICLE_QUERY.fullmatch(query.rstrip(".")) or ARTICLE_MENTION.search(query)
        if number:
            return self.search_number(number[1])

        terms = search_terms(query)
        source = CONSULTANT_INDEX
        entries = self.consultant_index
        results = self.rank(entries or {}, terms)
        if not results:
            mirror = self.mirror_index
            if mirror:
                source = BUKVA_INDEX
                results = self.rank(mirror, terms)
            elif entries is None:
                raise ValueError("Недоступны оба оглавления УК РФ. Поиск по теме не выполнен.")
        return {"source": source, "results": results}

    def search_number(self, number: str) -> dict:
        number = validate_number(number)
        for source, attribute in (
            (CONSULTANT_INDEX, "consultant_index"), (BUKVA_INDEX, "mirror_index"),
        ):
            index = getattr(self, attribute)
            if index and number in index:
                return {"source": source, "results": [short_entry(index[number])]}
        # The mirror can resolve an article by number without either index.
        article = self.article(number)
        return {"source": article["url"], "results": [short_entry(article)]}

    @staticmethod
    def rank(entries: dict, terms: set[str]) -> list[dict]:
        ranked = []
        for entry in entries.values():
            title = ARTICLE_TITLE.fullmatch(entry["title"])[2]
            keywords = words(title)
            score = sum(
                max((word_score(term, keyword) for keyword in keywords), default=0)
                for term in terms
            )
            if score:
                ranked.append((score, len(title), entry))
        ranked.sort(key=lambda row: (-row[0], row[1]))
        return [short_entry(entry) for _, _, entry in ranked[:MAX_RESULTS]]

    def article(self, number: str, offset: int = 0) -> dict:
        number = validate_number(number)
        if type(offset) is not int or offset < 0:
            raise ValueError("Смещение должно быть целым числом от 0.")
        if number not in self.articles:
            self.articles[number] = self.download_article(number)
        article = self.articles[number]
        text = article["text"]
        end = offset + PAGE_CHARS
        return {
            **article,
            "title": short_entry(article)["title"],
            "official_portal": OFFICIAL_PORTAL,
            "text": text[offset:end],
            "next_offset": end if end < len(text) else None,
        }

    def download_article(self, number: str) -> dict:
        urls = []
        primary = (self.consultant_index or {}).get(number)
        if primary:
            urls.append(primary["url"])
        urls.append(KLERK_ARTICLES + number + "/")
        for url in urls:
            try:
                return read_article(url, number)
            except SOURCE_ERRORS:
                continue
        raise ValueError(
            f"Не удалось получить текст статьи {number} УК РФ из доступных источников. "
            "Номер или применимая редакция не подтверждены."
        )


def validate_number(number: str) -> str:
    if not isinstance(number, str) or not ARTICLE_NUMBER.fullmatch(number):
        raise ValueError("Передайте номер статьи, например 37 или 158.1.")
    return number


def short_entry(entry: dict) -> dict:
    title = entry["title"]
    if len(title) > MAX_TITLE_CHARS:
        title = title[:MAX_TITLE_CHARS].rsplit(" ", 1)[0] + "…"
    return {"article": entry["article"], "title": title, "url": entry["url"]}
