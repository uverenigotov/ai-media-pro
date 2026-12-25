from __future__ import annotations

import difflib
import ipaddress
import json
import re
import socket
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable


MAX_PAGE_BYTES = 1_500_000
MAX_SITEMAP_PAGES = 8
REQUEST_TIMEOUT = 8
USER_AGENT = "AI-MEDIA-PRO-Zmeelov-Audit/1.0 (+https://github.com/uverenigotov/ai-media-pro)"
LOCAL_KEYWORDS = (
    "ремонт телевизор", "телевизор", "армавир", "телемастер",
    "ремонт", "диагностик", "мастер", "выезд", "led", "lcd",
    "гаранти", "заявк", "контакт",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_public_url(url: str) -> str:
    """Allow only public HTTP(S) hosts; block local/private targets and unsafe ports."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Разрешены только HTTP и HTTPS.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Некорректный адрес сайта.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Некорректный порт URL.") from exc
    if port not in (None, 80, 443):
        raise ValueError("Проверка нестандартных портов запрещена.")
    host = parsed.hostname.rstrip(".")
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            addresses = [
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            ]
        except OSError as exc:
            raise ValueError(f"Не удалось определить публичный адрес {host}: {exc}") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("URL ведёт на непубличный или локальный адрес; запрос заблокирован.")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_url(url: str) -> dict[str, Any]:
    safe_url = _validate_public_url(url)
    request = urllib.request.Request(
        safe_url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xml,text/plain;q=0.9,*/*;q=0.5"},
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
            status = int(response.status)
            content_type = response.headers.get("Content-Type", "")
            body = response.read(MAX_PAGE_BYTES + 1)
            if len(body) > MAX_PAGE_BYTES:
                body = body[:MAX_PAGE_BYTES]
                truncated = True
            else:
                truncated = False
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                content = body.decode(charset, errors="replace")
            except LookupError:
                content = body.decode("utf-8", errors="replace")
            return {
                "status_code": status,
                "final_url": response.geturl(),
                "content_type": content_type,
                "content": content,
                "truncated": truncated,
            }
    except urllib.error.HTTPError as exc:
        return {
            "status_code": int(exc.code),
            "final_url": exc.geturl(),
            "content_type": exc.headers.get("Content-Type", "") if exc.headers else "",
            "content": "",
            "truncated": False,
        }


def _robots_policy(base_url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlsplit(base_url)
    robots_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
    try:
        result = _read_url(robots_url)
    except Exception as exc:
        return True, f"robots.txt не удалось проверить: {exc}"
    if result["status_code"] == 404:
        return True, "robots.txt отсутствует (это не блокирует проверку)."
    if result["status_code"] >= 400:
        return True, f"robots.txt вернул HTTP {result['status_code']}."
    rules: list[tuple[str, str]] = []
    active_agent = False
    for raw in str(result.get("content") or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if key.lower() == "user-agent":
            active_agent = value == "*" or "AI-MEDIA-PRO" in value
        elif active_agent and key.lower() == "disallow" and value:
            rules.append(("disallow", value))
        elif active_agent and key.lower() == "allow" and value:
            rules.append(("allow", value))
    path = parsed.path or "/"
    matches = [(kind, rule) for kind, rule in rules if path.startswith(rule)]
    if matches:
        # The longest matching rule wins; Allow wins ties.
        kind, _ = max(matches, key=lambda item: (len(item[1]), item[0] == "allow"))
        if kind == "disallow":
            return False, "robots.txt запрещает проверку этой страницы; HTML не запрашивался."
    return True, "robots.txt проверен."


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.in_title = False
        self.description = ""
        self.robots = ""
        self.canonical = ""
        self.lang = ""
        self.headings: dict[str, list[str]] = {"h1": [], "h2": [], "h3": []}
        self._heading: str | None = None
        self._heading_text: list[str] = []
        self._title_text: list[str] = []
        self._skip_depth = 0
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag.lower() == "html":
            self.lang = values.get("lang", "")
        if tag.lower() == "meta":
            name = values.get("name", "").lower()
            if name == "description":
                self.description = values.get("content", "").strip()
            elif name == "robots":
                self.robots = values.get("content", "").strip()
        if tag.lower() == "link" and "canonical" in values.get("rel", "").lower().split():
            self.canonical = values.get("href", "").strip()
        if tag.lower() == "title":
            self.in_title = True
            self._title_text = []
        if tag.lower() in self.headings:
            self._heading = tag.lower()
            self._heading_text = []
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title" and self.in_title:
            self.title = " ".join(" ".join(self._title_text).split())
            self.in_title = False
        if self._heading == lower:
            value = " ".join(" ".join(self._heading_text).split())
            if value:
                self.headings[lower].append(value)
            self._heading = None
        if lower in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self._title_text.append(data)
        if self._heading:
            self._heading_text.append(data)
        if not self._skip_depth:
            clean = " ".join(data.split())
            if clean:
                self._text.append(clean)

    @property
    def text(self) -> str:
        return " ".join(self._text)


def _relevance(text: str, business_name: str = "", category: str = "", region: str = "") -> dict[str, Any]:
    """Generic project relevance heuristic; does not assume a single industry or city."""
    normalized = re.sub(r"\s+", " ", text.lower().replace("ё", "е"))
    terms = []
    for value in (business_name, category, region):
        for token in re.findall(r"[а-яa-z0-9]{4,}", str(value or "").lower().replace("ё", "е")):
            if token not in terms:
                terms.append(token)
    domain_terms = {
        "ремонт телевизоров": ["ремонт", "телевизор", "диагностик", "мастер", "армавир", "выезд"],
        "создание сайтов и ai-разработка": ["сайт", "разработ", "веб", "лендинг", "кодинг", "автоматизац", "ии"],
    }
    for key, values in domain_terms.items():
        if key in str(category or "").lower():
            terms.extend(value for value in values if value not in terms)
    found = [term for term in terms if term in normalized]
    score = min(100, round(len(found) / max(1, min(len(terms), 8)) * 100))
    return {"score": score, "matched_terms": found, "context_terms": terms}


def _sitemap_page_urls(base_url: str) -> tuple[str, list[str]]:
    """Read a bounded set of same-host page URLs from sitemap.xml."""
    parsed_base = urllib.parse.urlsplit(base_url)
    sitemap_url = urllib.parse.urlunsplit((parsed_base.scheme, parsed_base.netloc, "/sitemap.xml", "", ""))
    try:
        sitemap = _read_url(sitemap_url)
        if sitemap["status_code"] != 200:
            return f"HTTP {sitemap['status_code']}", []
        root = ET.fromstring(sitemap["content"])
        root_name = root.tag.rsplit("}", 1)[-1].lower()
        sitemap_documents = [sitemap["content"]]
        if root_name == "sitemapindex":
            sitemap_documents = []
            for node in list(root)[:2]:
                if node.tag.rsplit("}", 1)[-1].lower() != "sitemap":
                    continue
                loc = next((child.text for child in list(node)
                            if child.tag.rsplit("}", 1)[-1].lower() == "loc" and child.text), "")
                if not loc:
                    continue
                child_url = urllib.parse.urljoin(sitemap_url, loc.strip())
                if urllib.parse.urlsplit(child_url).hostname != parsed_base.hostname:
                    continue
                child = _read_url(child_url)
                if child["status_code"] == 200:
                    sitemap_documents.append(child["content"])
        elif root_name != "urlset":
            return "формат sitemap не распознан", []

        found: list[str] = []
        seen: set[str] = set()
        for document in sitemap_documents:
            try:
                document_root = ET.fromstring(document)
            except ET.ParseError:
                continue
            for node in document_root.iter():
                if node.tag.rsplit("}", 1)[-1].lower() != "loc" or not node.text:
                    continue
                candidate = urllib.parse.urldefrag(urllib.parse.urljoin(sitemap_url, node.text.strip()))[0]
                parts = urllib.parse.urlsplit(candidate)
                if parts.hostname != parsed_base.hostname or parts.scheme.lower() not in {"http", "https"} or parts.query:
                    continue
                try:
                    candidate = _validate_public_url(candidate)
                except ValueError:
                    continue
                if candidate.rstrip("/") == base_url.rstrip("/") or candidate in seen:
                    continue
                seen.add(candidate)
                found.append(candidate)
                if len(found) >= MAX_SITEMAP_PAGES:
                    return f"найден · внутренних URL в выборке: {len(found)} (лимит {MAX_SITEMAP_PAGES})", found
        return f"найден · внутренних URL: {len(found)}", found
    except Exception as exc:
        return f"ошибка проверки: {type(exc).__name__}: {exc}", []


def _fetch_internal_page(url: str) -> dict[str, Any]:
    allowed, robots_note = _robots_policy(url)
    if not allowed:
        return {"url": url, "status": "robots_blocked", "http_status": None,
                "robots": robots_note, "title": "", "description": "",
                "canonical": "", "meta_robots": "", "lang": "",
                "h1": [], "h2": [], "h3": [], "text": ""}
    page = _read_url(url)
    if page["status_code"] < 200 or page["status_code"] >= 400:
        return {"url": url, "status": "http_error", "http_status": page["status_code"],
                "robots": robots_note, "title": "", "description": "",
                "canonical": "", "meta_robots": "", "lang": "",
                "h1": [], "h2": [], "h3": [], "text": ""}
    if "html" not in str(page["content_type"]).lower() and "<html" not in page["content"].lower():
        return {"url": url, "status": "non_html", "http_status": page["status_code"],
                "robots": robots_note, "title": "", "description": "",
                "canonical": "", "meta_robots": "", "lang": "",
                "h1": [], "h2": [], "h3": [], "text": ""}
    parser = _PageParser()
    parser.feed(page["content"])
    return {"url": url, "status": "ok", "http_status": page["status_code"],
            "robots": robots_note, "title": parser.title,
            "description": parser.description, "canonical": parser.canonical,
            "meta_robots": parser.robots, "lang": parser.lang,
            "h1": parser.headings["h1"], "h2": parser.headings["h2"],
            "h3": parser.headings["h3"], "text": parser.text[:12000],
            "truncated": page["truncated"]}


def _sitemap_status(base_url: str) -> str:
    return _sitemap_page_urls(base_url)[0]


def fetch_site(url: str) -> dict[str, Any]:
    """Fetch one public homepage, respecting robots.txt and strict request limits."""
    safe_url = _validate_public_url(url)
    allowed, robots_note = _robots_policy(safe_url)
    if not allowed:
        return {
            "status": "robots_blocked", "http_status": None, "final_url": safe_url,
            "robots": robots_note, "sitemap": _sitemap_status(safe_url),
            "title": "", "description": "", "meta_robots": "", "canonical": "",
            "lang": "", "h1": [], "h2": [], "h3": [], "text": "",
            "truncated": False, "content_type": "",
        }
    page = _read_url(safe_url)
    if page["status_code"] < 200 or page["status_code"] >= 400:
        return {
            "status": "http_error", "http_status": page["status_code"], "final_url": page["final_url"],
            "robots": robots_note, "sitemap": _sitemap_status(safe_url),
            "title": "", "description": "", "meta_robots": "", "canonical": "",
            "lang": "", "h1": [], "h2": [], "h3": [], "text": "",
            "truncated": page["truncated"], "content_type": page["content_type"],
        }
    if "html" not in str(page["content_type"]).lower() and "<html" not in page["content"].lower():
        raise ValueError("Главная страница не вернула HTML.")
    parser = _PageParser()
    parser.feed(page["content"])
    sitemap_status, sitemap_urls = _sitemap_page_urls(safe_url)
    internal_pages: list[dict[str, Any]] = []
    for internal_url in sitemap_urls:
        try:
            internal_pages.append(_fetch_internal_page(internal_url))
        except Exception as exc:
            internal_pages.append({"url": internal_url, "status": "error",
                                   "http_status": None, "error": f"{type(exc).__name__}: {exc}",
                                   "title": "", "description": "", "h1": [], "h2": [], "h3": [], "text": ""})
    return {
        "status": "ok", "http_status": page["status_code"], "final_url": page["final_url"],
        "robots": robots_note, "sitemap": sitemap_status,
        "title": parser.title, "description": parser.description,
        "meta_robots": parser.robots, "canonical": parser.canonical,
        "lang": parser.lang, "h1": parser.headings["h1"],
        "h2": parser.headings["h2"], "h3": parser.headings["h3"],
        "text": parser.text[:30000], "truncated": page["truncated"],
        "content_type": page["content_type"], "internal_pages": internal_pages,
    }


def _recommendations(result: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    if result.get("status") != "ok":
        if result.get("status") == "robots_blocked":
            notes.append("Проверка HTML пропущена по запрету robots.txt.")
        else:
            notes.append("Проверить доступность сайта, HTTPS и ответ сервера.")
        return notes
    if not result.get("title"):
        notes.append("Добавить уникальный title с основным направлением проекта и целевой географией, если она важна.")
    elif len(result["title"]) > 65:
        notes.append("Сократить title: сейчас он длиннее 65 символов.")
    if not result.get("description"):
        notes.append("Добавить уникальный meta description с услугой или продуктом проекта и целевой аудиторией.")
    if not result.get("h1"):
        notes.append("Добавить один понятный H1 с основной услугой.")
    elif len(result["h1"]) > 1:
        notes.append("Проверить структуру: на главной найдено несколько H1.")
    region = str(result.get("_business_region", "")).strip()
    if region and region.lower() not in {"уточняется", "россия", "вся россия", "не указано"}:
        seo_fields = [result.get("title", ""), result.get("description", "")] + result.get("h1", [])
        if not any(region.lower() in item.lower() for item in seo_fields):
            notes.append(f"Проверить географическую привязку к целевому региону: {region}.")
    if not result.get("canonical"):
        notes.append("Проверить canonical; указать канонический URL страницы.")
    if "noindex" in str(result.get("meta_robots", "")).lower():
        notes.append("Внимание: meta robots содержит noindex — страница может исключаться из индекса.")
    if result.get("sitemap", "").startswith("HTTP 404"):
        notes.append("Добавить sitemap.xml и указать его в robots.txt.")
    relevance = result.get("relevance") or _relevance(
        " ".join([result.get("title", ""), result.get("description", ""),
                  " ".join(result.get("h1", [])), " ".join(result.get("h2", [])),
                  result.get("text", "")]),
        result.get("_business_name", ""), result.get("_business_category", ""),
        result.get("_business_region", ""),
    )
    if relevance["score"] < 30:
        notes.append("Усилить содержательную релевантность основному направлению этого проекта.")
    if result.get("truncated"):
        notes.append("HTML превысил лимит чтения; контентная оценка может быть неполной.")
    return notes



def _page_health(result: dict[str, Any]) -> dict[str, Any]:
    """Score observable on-page basics; unavailable pages are never scored as weak."""
    if result.get("status") != "ok":
        return {"level": "not_assessed", "score": None, "issues": [], "word_count": 0}

    score = 100
    issues: list[str] = []
    title = str(result.get("title") or "").strip()
    description = str(result.get("description") or "").strip()
    headings = result.get("h1") or []
    h2 = result.get("h2") or []
    text = str(result.get("text") or "")
    word_count = len(re.findall(r"\w+", text, flags=re.UNICODE))

    if not title:
        score -= 20
        issues.append("Не найден title.")
    elif len(title) > 65:
        score -= 6
        issues.append(f"Title длиннее 65 символов ({len(title)}).")
    if not description:
        score -= 15
        issues.append("Не найден meta description.")
    elif len(description) < 70:
        score -= 5
        issues.append(f"Meta description короткий ({len(description)} символов).")
    elif len(description) > 170:
        score -= 5
        issues.append(f"Meta description длинный ({len(description)} символов).")
    if not headings:
        score -= 15
        issues.append("Не найден H1.")
    elif len(headings) > 1:
        score -= 5
        issues.append(f"Найдено несколько H1 ({len(headings)}).")
    if word_count < 100:
        score -= 20
        issues.append(f"Мало индексируемого текстового содержания ({word_count} слов).")
    elif word_count < 250:
        score -= 10
        issues.append(f"Небольшой объём текстового содержания ({word_count} слов).")
    if not h2:
        score -= 5
        issues.append("Нет подзаголовков H2.")
    if not result.get("canonical"):
        score -= 5
        issues.append("Не найден canonical.")
    blocked = "noindex" in str(result.get("meta_robots") or "").lower()
    if blocked:
        issues.append("Обнаружен noindex: проверьте, должна ли страница индексироваться.")
    relevance_score = (result.get("relevance") or {}).get("score")
    if relevance_score is not None and int(relevance_score) < 30:
        score -= 10
        issues.append("Слабое совпадение содержания с тематикой проекта (эвристика).")

    score = max(0, min(100, score))
    level = "critical" if blocked else ("weak" if score < 60 else "attention" if score < 80 else "healthy")
    return {"level": level, "score": score, "issues": issues, "word_count": word_count}



def ensure_site_audit_schema(db_path: str | Path) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_site_audit_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                site_count INTEGER NOT NULL,
                status TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_site_audit_pages (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                site_id INTEGER NOT NULL,
                business_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                status TEXT NOT NULL,
                http_status INTEGER,
                relevance_score INTEGER,
                report_json TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES serp_site_audit_runs(run_id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_serp_site_audit_pages_site_date ON serp_site_audit_pages(site_id, checked_at)")


def audit_registered_sites(
    db_path: str | Path,
    sites: list[dict[str, Any]] | None = None,
    fetcher: Callable[[str], dict[str, Any]] = fetch_site,
) -> dict[str, Any]:
    from .business_registry import list_business_sites

    ensure_site_audit_schema(db_path)
    selected = sites if sites is not None else list_business_sites(db_path)
    started = _now()
    reports: list[dict[str, Any]] = []
    for site in selected:
        try:
            result = fetcher(str(site["url"]))
            result = dict(result)
            result.setdefault("status", "ok")
            result.setdefault("title", "")
            result.setdefault("description", "")
            result.setdefault("h1", [])
            result.setdefault("h2", [])
            result.setdefault("h3", [])
            result.setdefault("text", "")
            result.setdefault("internal_pages", [])
            for internal_page in result["internal_pages"]:
                internal_page["_business_name"] = site.get("business_name", "")
                internal_page["_business_category"] = site.get("business_category", "")
                internal_page["_business_region"] = site.get("business_region", "")
                internal_page["relevance"] = _relevance(
                    " ".join([internal_page.get("title", ""), internal_page.get("description", ""),
                              " ".join(internal_page.get("h1", [])), " ".join(internal_page.get("h2", [])),
                              internal_page.get("text", "")]),
                    internal_page["_business_name"], internal_page["_business_category"],
                    internal_page["_business_region"],
                )
                internal_page["recommendations"] = _recommendations(internal_page)
                internal_page["page_health"] = _page_health(internal_page)
            result["_business_name"] = site.get("business_name", "")
            result["_business_category"] = site.get("business_category", "")
            result["_business_region"] = site.get("business_region", "")
            result["relevance"] = _relevance(
                " ".join([result.get("title", ""), result.get("description", ""),
                          " ".join(result.get("h1", [])), " ".join(result.get("h2", [])),
                          result.get("text", "")]),
                result["_business_name"], result["_business_category"], result["_business_region"],
            )
            result["recommendations"] = _recommendations(result)
            result["page_health"] = _page_health(result)
        except Exception as exc:
            result = {
                "status": "error", "http_status": None, "final_url": site["url"],
                "error": f"{type(exc).__name__}: {exc}", "title": "",
                "description": "", "h1": [], "h2": [], "h3": [], "text": "",
                "relevance": {"score": 0, "matched_terms": []},
                "recommendations": ["Не удалось получить страницу; проверить DNS, SSL и доступность из сервера приложения."],
                "page_health": {"level": "not_assessed", "score": None, "issues": [], "word_count": 0},
            }
        reports.append({
            "site_id": int(site["site_id"]),
            "business_id": int(site["business_id"]),
            "business_name": site.get("business_name", ""),
            "label": site.get("label", ""),
            "url": site["url"],
            **result,
        })

    successful = [item for item in reports if item.get("status") == "ok"]
    for index, current in enumerate(successful):
        current_text = " ".join([
            current.get("title", ""), current.get("description", ""),
            " ".join(current.get("h1", [])), current.get("text", ""),
        ]).lower()
        current["duplicate_matches"] = []
        current_tokens = set(re.findall(r"[а-яa-z0-9]{3,}", current_text))
        for other in successful[index + 1:]:
            if int(other.get("business_id", -1)) != int(current.get("business_id", -2)):
                continue
            other_text = " ".join([
                other.get("title", ""), other.get("description", ""),
                " ".join(other.get("h1", [])), other.get("text", ""),
            ]).lower()
            other_tokens = set(re.findall(r"[а-яa-z0-9]{3,}", other_text))
            union = current_tokens | other_tokens
            similarity = len(current_tokens & other_tokens) / len(union) if union else 0.0
            if similarity >= 0.65:
                current["duplicate_matches"].append({"url": other["url"], "similarity": round(similarity, 3)})
                other.setdefault("duplicate_matches", []).append({"url": current["url"], "similarity": round(similarity, 3)})
                current["recommendations"].append(f"Высокое текстовое сходство с {other['url']} ({similarity:.0%}); проверить дублирование и распределение запросов.")
                other["recommendations"].append(f"Высокое текстовое сходство с {current['url']} ({similarity:.0%}); проверить дублирование и распределение запросов.")

    finished = _now()
    run_status = "success" if reports and all(item.get("status") == "ok" for item in reports) else "partial"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        cursor = conn.execute(
            "INSERT INTO serp_site_audit_runs (started_at, finished_at, site_count, status) VALUES (?, ?, ?, ?)",
            (started, finished, len(reports), run_status),
        )
        run_id = int(cursor.lastrowid)
        for item in reports:
            conn.execute(
                """INSERT INTO serp_site_audit_pages
                   (run_id, site_id, business_id, url, status, http_status, relevance_score, report_json, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, item["site_id"], item["business_id"], item["url"],
                    item.get("status", "error"), item.get("http_status"),
                    int(item.get("relevance", {}).get("score", 0)),
                    json.dumps(item, ensure_ascii=False), finished,
                ),
            )
    return {"run_id": run_id, "status": run_status, "reports": reports, "checked_at": finished}


def list_site_audit_runs(db_path: str | Path, limit: int = 10) -> list[dict[str, Any]]:
    ensure_site_audit_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM serp_site_audit_runs ORDER BY run_id DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    return [dict(row) for row in rows]


def list_site_audit_pages(db_path: str | Path, run_id: int) -> list[dict[str, Any]]:
    ensure_site_audit_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM serp_site_audit_pages WHERE run_id = ? ORDER BY relevance_score DESC, site_id",
            (int(run_id),),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["report"] = json.loads(item.pop("report_json"))
        result.append(item)
    return result


def render_site_audit(st, db_path: str | Path) -> None:
    from .business_registry import list_business_sites

    sites = list_business_sites(db_path)
    st.markdown("### 🔎 Аудит сайтов")
    st.caption(
        "Единый аудит сайтов разных проектов: ремонт, веб-разработка и новые направления. "
        "Релевантность рассчитывается по карточке проекта; дубли сравниваются внутри проекта. "
        "Проверка запускается вручную, платные API не используются."
    )
    if not sites:
        st.info("Сначала добавьте сайты в реестр бизнеса.")
        return
    st.dataframe(
        [{
            "Сайт": row["url"], "Проект": row["business_name"],
            "Описание": row["label"], "Приоритет": row["priority"],
        } for row in sites],
        use_container_width=True, hide_index=True,
    )
    st.caption("Проверяется главная страница и до 8 внутренних URL из sitemap.xml: HTTP/HTTPS, robots.txt, title, description, H1–H3, canonical, тематическая и региональная релевантность, сходство текстов внутри проекта. Это не замер позиций в поиске.")
    from .business_registry import list_businesses, add_business_site
    businesses = list_businesses(db_path, include_inactive=False)
    with st.expander("➕ Добавить сайт в аудит"):
        if businesses:
            with st.form("zmeelov_add_audit_site_form"):
                project_id = st.selectbox(
                    "Проект / бизнес", [item["business_id"] for item in businesses],
                    format_func=lambda value: next(item["name"] for item in businesses if item["business_id"] == value),
                )
                new_site_url = st.text_input("Адрес сайта", placeholder="https://example.ru")
                new_site_label = st.text_input("Название / назначение сайта")
                new_site_primary = st.checkbox("Основной сайт проекта", value=False)
                add_site_submit = st.form_submit_button("Добавить сайт")
            if add_site_submit:
                try:
                    priority = max([int(item["priority"]) for item in sites if int(item["business_id"]) == int(project_id)] or [0]) + 1
                    add_business_site(db_path, business_id=project_id, url=new_site_url,
                                      label=new_site_label, priority=priority, is_primary=new_site_primary)
                    st.success("Сайт добавлен в реестр аудита.")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
    project_filter = st.selectbox(
        "Что проверять", ["Все проекты"] + [item["name"] for item in businesses],
        key="zmeelov_audit_project_filter",
    )
    selected_sites = sites
    if project_filter != "Все проекты":
        selected_business = next(item for item in businesses if item["name"] == project_filter)
        selected_sites = [item for item in sites if int(item["business_id"]) == int(selected_business["business_id"])]
    if st.button("Проверить выбранные сайты", key="zmeelov_audit_all_sites", type="primary"):
        with st.spinner("Проверяю сайты. Каждый адрес проверяется отдельно…"):
            report = audit_registered_sites(db_path, selected_sites)
        ok_count = sum(1 for item in report["reports"] if item.get("status") == "ok")
        st.success(f"Проверка сохранена. Успешно: {ok_count} из {len(report['reports'])}. ID отчёта: {report['run_id']}.")
        st.rerun()

    runs = list_site_audit_runs(db_path)
    if not runs:
        st.info("Истории пока нет. Нажмите кнопку выше, чтобы выполнить первую проверку.")
        return
    latest = runs[0]
    st.markdown("#### Последний отчёт")
    st.caption(f"Проверено: {latest['finished_at']} · Статус: {latest['status']} · Сайтов: {latest['site_count']}")
    pages = list_site_audit_pages(db_path, int(latest["run_id"]))
    st.dataframe(
        [{
            "Сайт": row["url"],
            "HTTP": row["http_status"] or "—",
            "Статус": row["status"],
            "Релевантность (эвристика)": row["relevance_score"],
            "Замечаний": len(row["report"].get("recommendations", [])),
            "Внутренних URL": len(row["report"].get("internal_pages", [])),
            "Успешно внутренних": sum(1 for page in row["report"].get("internal_pages", []) if page.get("status") == "ok"),
            "Title": row["report"].get("title", "")[:100],
            "H1": " | ".join(row["report"].get("h1", []))[:100],
        } for row in pages],
        use_container_width=True, hide_index=True,
    )

    weak_page_rows = []
    for row in pages:
        report = row["report"]
        candidates = [{
            "Тип": "Главная",
            "URL": report.get("url", row["url"]),
            "Title": report.get("title", ""),
            "health": report.get("page_health") or {},
        }]
        for inner in report.get("internal_pages", []):
            candidates.append({
                "Тип": "Внутренняя",
                "URL": inner.get("url", ""),
                "Title": inner.get("title", ""),
                "health": inner.get("page_health") or {},
            })
        for candidate in candidates:
            health = candidate["health"]
            if health.get("level") in {"critical", "weak", "attention"}:
                weak_page_rows.append({
                    "Проект": report.get("business_name", ""),
                    "Сайт": row["url"],
                    "Тип": candidate["Тип"],
                    "URL страницы": candidate["URL"],
                    "Оценка": health.get("score") if health.get("score") is not None else "—",
                    "Статус": health.get("level"),
                    "Слабые места": "; ".join(health.get("issues", [])),
                    "Title": candidate["Title"][:100],
                })
    st.markdown("#### Слабые страницы собственных сайтов")
    if weak_page_rows:
        st.dataframe(weak_page_rows, use_container_width=True, hide_index=True)
        st.caption("Оценка 0–100 — эвристика on-page полноты, а не прогноз позиций. Ошибки доступа и robots-blocked не получают низкую оценку.")
    else:
        st.success("По последнему отчёту страницы с выраженными on-page недостатками не выявлены.")

    options = {f"{row['url']} · {row['status']}": row for row in pages}
    selected_label = st.selectbox("Подробности проверки", list(options), key="zmeelov_audit_detail")
    selected = options[selected_label]["report"]
    st.markdown("**Title:** " + (selected.get("title") or "не найден"))
    st.markdown("**Meta description:** " + (selected.get("description") or "не найден"))
    st.markdown("**H1:** " + ("; ".join(selected.get("h1", [])) or "не найден"))
    st.markdown("**Canonical:** " + (selected.get("canonical") or "не найден"))
    st.markdown("**Robots:** " + str(selected.get("robots", "—")))
    st.markdown("**Sitemap:** " + str(selected.get("sitemap", "—")))
    if selected.get("error"):
        st.error(selected["error"])
    for note in selected.get("recommendations", []):
        st.warning(note)
    internal_pages = selected.get("internal_pages", [])
    if internal_pages:
        with st.expander(f"Внутренние страницы из sitemap.xml ({len(internal_pages)})"):
            st.dataframe([{
                "URL": page.get("url", ""), "HTTP": page.get("http_status") or "—",
                "Статус": page.get("status", ""), "Title": page.get("title", "")[:100],
                "H1": " | ".join(page.get("h1", []))[:100],
                "Релевантность": page.get("relevance", {}).get("score", 0),
                "Замечаний": len(page.get("recommendations", [])),
            } for page in internal_pages], use_container_width=True, hide_index=True)
    with st.expander("История аудитов"):
        st.dataframe(
            [{
                "ID": row["run_id"], "Дата": row["finished_at"],
                "Сайтов": row["site_count"], "Статус": row["status"],
            } for row in runs],
            use_container_width=True, hide_index=True,
        )
