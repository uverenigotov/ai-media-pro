from __future__ import annotations

import base64
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


class SerpProviderError(RuntimeError):
    pass


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
               payload: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            http_status = int(getattr(response, "status", 200) or 200)
    except Exception as exc:
        from urllib.error import HTTPError
        status = int(exc.code) if isinstance(exc, HTTPError) else None
        detail = f"HTTP {status}" if status else type(exc).__name__
        if isinstance(exc, HTTPError):
            try:
                body = exc.read(2048).decode("utf-8", errors="replace")
                parsed_error = json.loads(body) if body.strip().startswith("{") else {}
                provider_message = _clean(parsed_error.get("error") or parsed_error.get("message") or "")
                provider_message = re.sub(r"https?://\S+", "[адрес скрыт]", provider_message)
                provider_message = re.sub(r"(?i)(api[_ -]?key|token|secret)\s*[:=]\s*\S+", r"\1=[скрыто]", provider_message)
                if provider_message:
                    detail += f": {provider_message[:240]}"
            except Exception:
                pass
        error = SerpProviderError(f"Ошибка обращения к поисковому источнику: {detail}.")
        error.http_status = status
        error.error_type = type(exc).__name__
        raise error from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        error = SerpProviderError("Поисковый источник вернул ответ в неожиданном формате.")
        error.http_status = http_status
        error.error_type = type(exc).__name__
        raise error from exc
    if not isinstance(parsed, dict):
        error = SerpProviderError("Поисковый источник вернул некорректный ответ.")
        error.http_status = http_status
        error.error_type = "InvalidResponse"
        raise error
    parsed["_http_status"] = http_status
    return parsed




def _http_xml(url: str, *, timeout: int = 60) -> tuple[ET.Element, int]:
    """Fetch and parse an XML API response without logging credentials or full URLs."""
    request = Request(url, headers={"Accept": "application/xml,text/xml"})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            http_status = int(getattr(response, "status", 200) or 200)
    except Exception as exc:
        from urllib.error import HTTPError
        status = int(exc.code) if isinstance(exc, HTTPError) else None
        detail = f"HTTP {status}" if status else type(exc).__name__
        error = SerpProviderError(f"Ошибка обращения к XMLstock Google: {detail}.")
        error.http_status = status
        error.error_type = type(exc).__name__
        raise error from exc
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        error = SerpProviderError("XMLstock Google вернул ответ, который не удалось разобрать как XML.")
        error.http_status = http_status
        error.error_type = "InvalidXML"
        raise error from exc
    return root, http_status


def _xml_local_name(element: ET.Element) -> str:
    return str(element.tag).rsplit("}", 1)[-1].lower()


def _xml_text(element: ET.Element, *names: str) -> str:
    wanted = {name.lower() for name in names}
    for child in element.iter():
        if child is element:
            continue
        if _xml_local_name(child) in wanted and child.text:
            return _clean(child.text)
    return ""


def _domain(url: str) -> str:
    """Return an ASCII IDNA hostname so internationalized domains remain valid."""
    try:
        host = (urlsplit(str(url or "")).hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def _clean(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return ""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _provider_error(result: dict[str, Any], fallback: str) -> SerpProviderError:
    message = _clean(result.get("error") or result.get("message") or "")
    message = re.sub(r"https?://\S+", "[адрес скрыт]", message)
    message = re.sub(r"(?i)(api[_ -]?key|token|secret)\s*[:=]\s*\S+", r"\1=[скрыто]", message)
    error = SerpProviderError(fallback + (f": {message[:240]}" if message else ""))
    error.http_status = result.get("_http_status")
    error.error_type = "ProviderError"
    return error


class _YandexResultParser(HTMLParser):
    """Extract visible anchors and their nearby text from Yandex HTML snapshots."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.current: dict[str, Any] | None = None
        self.items: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): (value or "") for key, value in attrs}
        marker = " ".join((attr.get("class", ""), attr.get("id", ""), attr.get("data-testid", ""))).lower()
        self.stack.append(marker)
        if tag.lower() == "a" and attr.get("href"):
            self.current = {
                "url": attr["href"], "title": "", "text": "",
                "ad_context": any(
                    re.search(r"(^|[-_ ])(adv|ad|advert|direct|commercial)([-_ ]|$)", part)
                    for part in self.stack
                ),
            }

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            value = _clean(data)
            if value:
                self.current["text"] = (self.current["text"] + " " + value).strip()
                if not self.current["title"]:
                    self.current["title"] = value

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.current is not None:
            item = self.current
            if item["url"].startswith(("http://", "https://")) and item["text"]:
                self.items.append(item)
            self.current = None
        if self.stack:
            self.stack.pop()


def _parse_yandex_html(encoded: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    try:
        html = base64.b64decode(encoded, validate=True).decode("utf-8", errors="replace")
    except (ValueError, TypeError):
        raise SerpProviderError("Yandex Search API вернул HTML, который не удалось декодировать.")
    parser = _YandexResultParser()
    parser.feed(html)
    organic: list[dict[str, Any]] = []
    ads: list[dict[str, Any]] = []
    seen: set[tuple[str, bool]] = set()
    for item in parser.items:
        domain = _domain(item["url"])
        if not domain or domain.endswith(("yandex.ru", "yandex.com", "ya.ru")):
            continue
        key = (item["url"], bool(item["ad_context"]))
        if key in seen:
            continue
        seen.add(key)
        result = {
            "domain": domain, "url": item["url"],
            "title": item["title"] or item["text"],
            "snippet": item["text"], "ad_text": item["text"],
            "advertiser": "", "display_url": domain,
        }
        (ads if item["ad_context"] else organic).append(result)
    # HTML layout is dynamic; never label uncertain blocks as ads.
    return organic, ads


YANDEX_REGION_FALLBACKS = {
    "армавир": "10987",
    "россия": "225",
    "краснодар": "35",
    "краснодарский край": "10995",
}
SERPAPI_LOCATION_FALLBACKS = {
    "армавир": "Armavir, Krasnodar Krai, Russia",
    "россия": "Russia",
    "краснодар": "Krasnodar, Russia",
    "краснодарский край": "Krasnodar Krai, Russia",
}


def fetch_yandex_search(*, query: str, region_id: str, api_key: str,
                        folder_id: str, page: int = 0,
                        location_name: str = "") -> dict[str, Any]:
    if not api_key or not folder_id:
        raise SerpProviderError("Для Яндекса нужны YANDEX_SEARCH_API_KEY и YANDEX_SEARCH_FOLDER_ID.")
    effective_region = str(region_id or YANDEX_REGION_FALLBACKS.get(str(location_name or "").strip().lower(), "")).strip()
    if not effective_region:
        raise SerpProviderError("Для этого региона не найден ID Яндекса. Укажите его в цели мониторинга.")
    body = {
        "query": {
            "searchType": "SEARCH_TYPE_RU",
            "queryText": str(query),
            "familyMode": "FAMILY_MODE_MODERATE",
            "page": str(max(0, int(page))),
        },
        "groupSpec": {"groupsOnPage": "10"},
        "region": effective_region,
        "l10n": "LOCALIZATION_RU",
        "folderId": str(folder_id),
        "responseFormat": "FORMAT_HTML",
    }
    result = _http_json(
        "https://searchapi.api.cloud.yandex.net/v2/web/search",
        method="POST",
        headers={"Authorization": f"Api-Key {api_key}", "Content-Type": "application/json"},
        payload=body,
    )
    if result.get("error"):
        raise _provider_error(result, "Yandex Search API вернул ошибку")
    raw_data = result.get("rawData")
    if not raw_data:
        raise SerpProviderError("В ответе Яндекса отсутствует HTML поисковой выдачи.")
    organic, ads = _parse_yandex_html(str(raw_data))
    return {
        "provider": "yandex_search_api",
        "http_status": result.get("_http_status"),
        "organic": organic[:100],
        "ads": ads[:50],
        "raw_result_count": len(organic) + len(ads),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "region_id": effective_region,
        "warnings": [
            "Рекламные блоки распознаются по HTML-разметке Яндекса; часть динамических объявлений может не попасть в снимок."
        ],
    }



XMLSTOCK_REGION_FALLBACKS = {
    "армавир": "10987",
    "россия": "225",
    "краснодар": "35",
    "краснодарский край": "10995",
}


def get_yandex_provider_name(secrets: Any) -> str:
    """Resolve the Yandex SERP provider; XMLstock is the default source."""
    configured = _secret_value(secrets, "YANDEX_SERP_PROVIDER").strip().lower()
    if configured in {"xmlstock", "yandex_search_api"}:
        return configured
    if configured:
        raise SerpProviderError(
            "YANDEX_SERP_PROVIDER должен быть xmlstock или yandex_search_api."
        )
    return "xmlstock"


def fetch_yandex_xmlstock(
    *, query: str, region_id: str, location_name: str,
    user_id: str, api_key: str, page: int = 0, ads: bool = True,
) -> dict[str, Any]:
    """Fetch one live Yandex SERP page through XMLstock and normalize its JSON."""
    if not user_id or not api_key:
        raise SerpProviderError(
            "Для XMLstock задайте XMLSTOCK_USER_ID и XMLSTOCK_API_KEY в Secrets."
        )
    effective_region = str(
        region_id or XMLSTOCK_REGION_FALLBACKS.get(str(location_name or "").strip().lower(), "")
    ).strip()
    if not effective_region:
        raise SerpProviderError(
            "Для XMLstock не найден ID региона. Укажите provider_region_id в наборе мониторинга."
        )
    params = {
        "user": str(user_id),
        "key": str(api_key),
        "query": str(query),
        "lr": effective_region,
        "page": str(max(0, int(page))),
        "ads": "1" if ads else "0",
    }
    result = _http_json(
        "https://xmlstock.com/yandexlive/json/?" + urlencode(params),
        timeout=60,
    )
    api_error = result.get("error")
    api_code = result.get("error_code") or result.get("errorCode")
    if isinstance(api_error, dict):
        api_code = api_code or api_error.get("code")
        api_message = _clean(api_error.get("message") or api_error.get("description"))
    else:
        api_message = _clean(api_error)
    if api_error not in (None, "", False, 0) or api_code not in (None, "", 0, "0"):
        code_text = str(api_code or api_error or "").strip()
        known = {
            "15": "по запросу не найдена выдача",
            "31": "неверный USER ID",
            "32": "достигнут дневной лимит",
            "42": "неверный API KEY",
            "55": "слишком много запросов в секунду",
            "101": "сервис временно недоступен",
            "110": "нет свободных каналов",
            "200": "недостаточно средств на балансе",
        }
        detail = known.get(code_text, api_message or "ошибка API")
        error = SerpProviderError(f"XMLstock: {detail} (код {code_text}).")
        error.http_status = result.get("_http_status")
        error.error_type = "XMLstockAPIError"
        raise error

    raw_items = result.get("results") or {}
    if isinstance(raw_items, dict):
        items = list(raw_items.items())
        items.sort(key=lambda pair: int(pair[0]) if str(pair[0]).isdigit() else 10**9)
    elif isinstance(raw_items, list):
        items = list(enumerate(raw_items, start=1))
    else:
        raise SerpProviderError("XMLstock вернул некорректную структуру results.")

    organic: list[dict[str, Any]] = []
    ad_results: list[dict[str, Any]] = []
    skipped_types: set[str] = set()
    for fallback_position, raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        kind = _clean(raw_item.get("contenttype") or raw_item.get("type")).lower()
        if kind == "organic":
            destination = organic
        elif re.search(r"(?:^|[_ -])(ad|ads|adv|advert|advertising|direct|commercial)(?:$|[_ -])", kind):
            destination = ad_results
        else:
            if kind:
                skipped_types.add(kind)
            continue
        url = _clean(raw_item.get("url") or raw_item.get("link"))
        domain = _domain(url)
        if not url or not domain:
            continue
        try:
            position = int(fallback_position)
        except (TypeError, ValueError):
            position = len(destination) + 1
        title = _clean(raw_item.get("title") or raw_item.get("name"))
        snippet = _clean(
            raw_item.get("passage") or raw_item.get("snippet")
            or raw_item.get("description") or raw_item.get("text")
        )
        advertiser = _clean(raw_item.get("advertiser") or raw_item.get("display_name"))
        destination.append({
            "domain": domain,
            "url": url,
            "title": title,
            "snippet": snippet,
            "ad_text": " ".join(part for part in (title, snippet) if part) if destination is ad_results else "",
            "advertiser": advertiser,
            "display_url": _clean(raw_item.get("display_url") or domain),
            "position": position,
            "contenttype": kind,
        })

    raw_date = _clean(result.get("date"))
    checked_at = ""
    if re.fullmatch(r"\d{8}T\d{6}", raw_date):
        checked_at = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}T{raw_date[9:11]}:{raw_date[11:13]}:{raw_date[13:15]}"
    if not checked_at:
        checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    warnings = []
    if skipped_types:
        warnings.append(
            "XMLstock вернул дополнительные типы блоков, не включённые в organic/ads: "
            + ", ".join(sorted(skipped_types))
        )
    return {
        "provider": "xmlstock_yandex",
        "http_status": result.get("_http_status"),
        "organic": organic,
        "ads": ad_results,
        "raw_result_count": len(organic) + len(ad_results),
        "checked_at": checked_at,
        "region_id": effective_region,
        "warnings": warnings,
        "provider_metadata": {
            "query": _clean(result.get("query") or query),
            "provider_date": raw_date,
            "found": result.get("found"),
            "found_human": _clean(result.get("found-human")),
            "page": result.get("page", page),
            "first": result.get("first"),
            "last": result.get("last"),
            "ads_requested": bool(ads),
        },
    }



def fetch_google_xmlstock(
    *, query: str, region_id: str, location_name: str,
    user_id: str, api_key: str, language: str = "ru",
    page: int = 0, device: str = "desktop", domain: str = "ru",
) -> dict[str, Any]:
    """Fetch one Google XML Search page and normalize its documented XML structure."""
    if not user_id or not api_key:
        raise SerpProviderError(
            "Для Google через XMLstock задайте XMLSTOCK_USER_ID и XMLSTOCK_API_KEY в Secrets."
        )
    effective_region = str(
        region_id or XMLSTOCK_REGION_FALLBACKS.get(str(location_name or "").strip().lower(), "")
    ).strip()
    if not effective_region:
        raise SerpProviderError(
            "Для Google XMLstock не найден ID региона. Укажите provider_region_id "
            "в цели мониторинга, чтобы не использовать регион по умолчанию из аккаунта."
        )
    params = {
        "user": str(user_id),
        "key": str(api_key),
        "query": str(query),
        "lr": effective_region,
        "page": str(max(0, int(page))),
        "device": device if device in {"desktop", "mobile", "tablet"} else "desktop",
        "hl": str(language or "ru").split("-")[0],
        "domain": str(domain or "ru").strip().lower(),
        "punycode": "0",
    }
    request_url = "https://xmlstock.com/google/xml/?" + urlencode(params)
    root, http_status = _http_xml(request_url, timeout=60)

    error_node = next(
        (node for node in root.iter() if _xml_local_name(node) == "error"),
        None,
    )
    if error_node is not None:
        code = str(error_node.attrib.get("code") or _xml_text(error_node, "code") or "").strip()
        message = _clean(" ".join(error_node.itertext()))
        known = {
            "2": "пустой поисковый запрос",
            "3": "неверный параметр запроса",
            "4": "неверный параметр запроса",
            "5": "неверный параметр запроса",
            "6": "неверный параметр запроса",
            "7": "неверный параметр запроса",
            "8": "неверный параметр запроса",
            "9": "неверный параметр запроса",
            "10": "неверный параметр запроса",
            "11": "неверный параметр запроса",
            "12": "неверный параметр запроса",
            "13": "неверный параметр запроса",
            "14": "неверный параметр запроса",
            "15": "по запросу нет результатов",
            "31": "пользователь с таким ID не зарегистрирован",
            "32": "достигнут суточный лимит запросов",
            "42": "неверный API KEY",
            "55": "превышена допустимая частота запросов",
            "101": "сервис Google XML временно недоступен",
            "110": "нет свободных каналов сбора",
            "200": "недостаточно средств на балансе",
        }
        detail = known.get(code, message or "ошибка API")
        error = SerpProviderError(
            f"XMLstock Google: {detail}" + (f" (код {code})." if code else ".")
        )
        error.http_status = http_status
        error.error_type = "XMLstockAPIError"
        raise error

    organic: list[dict[str, Any]] = []
    groups = [node for node in root.iter() if _xml_local_name(node) == "group"]
    for group in groups:
        try:
            group_position = int(group.attrib.get("id") or 0)
        except (TypeError, ValueError):
            group_position = 0
        docs = [node for node in group if _xml_local_name(node) == "doc"]
        for doc in docs:
            url = _xml_text(doc, "url")
            domain_name = _domain(url)
            if not domain_name:
                continue
            kind = _xml_text(doc, "contenttype").lower()
            if kind and kind != "organic":
                continue
            title = _xml_text(doc, "title")
            passages = [
                _clean(node.text)
                for node in doc.iter()
                if _xml_local_name(node) == "passage" and node.text
            ]
            organic.append({
                "domain": domain_name,
                "url": url,
                "title": title,
                "snippet": " ".join(passages),
                "position": group_position or len(organic) + 1,
                "ad_text": "",
                "advertiser": "",
                "display_url": domain_name,
                "contenttype": kind or "organic",
                "breadcrumbs": _xml_text(doc, "breadcrumbs"),
            })

    # Some XML responses may omit <group> wrappers; still accept documented <doc> nodes.
    if not organic and not groups:
        for doc in (node for node in root.iter() if _xml_local_name(node) == "doc"):
            url = _xml_text(doc, "url")
            domain_name = _domain(url)
            if not domain_name:
                continue
            organic.append({
                "domain": domain_name,
                "url": url,
                "title": _xml_text(doc, "title"),
                "snippet": " ".join(
                    _clean(node.text) for node in doc.iter()
                    if _xml_local_name(node) == "passage" and node.text
                ),
                "position": len(organic) + 1,
                "ad_text": "",
                "advertiser": "",
                "display_url": domain_name,
                "contenttype": _xml_text(doc, "contenttype") or "organic",
                "breadcrumbs": _xml_text(doc, "breadcrumbs"),
            })

    if not organic:
        raise SerpProviderError(
            "XMLstock Google вернул корректный XML, но в нём нет органических документов."
        )
    return {
        "provider": "xmlstock_google",
        "http_status": http_status,
        "organic": organic[:100],
        "ads": [],
        "raw_result_count": len(organic),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "region_id": effective_region,
        "warnings": [
            "Google XML Search предоставляет органическую выдачу; рекламные блоки в этот снимок не включаются."
        ],
        "provider_metadata": {
            "query": _xml_text(root, "query") or str(query),
            "page": max(0, int(page)),
            "device": params["device"],
            "language": params["hl"],
            "google_domain": params["domain"],
            "response_format": "xml",
        },
    }

def fetch_google_serpapi(*, query: str, location: str, country_code: str,
                         language: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        raise SerpProviderError("Для Google задайте SERPAPI_API_KEY. Доступен бесплатный тариф с лимитом провайдера.")
    params = {
        "engine": "google", "q": str(query), "location": str(location),
        "gl": str(country_code or "ru").lower(),
        "hl": str(language or "ru").split("-")[0],
        "api_key": api_key,
    }
    result = _http_json("https://serpapi.com/search.json?" + urlencode(params), timeout=45)
    if result.get("error"):
        raise _provider_error(result, "Google SERP API вернул ошибку")
    organic = []
    for index, item in enumerate(result.get("organic_results") or [], start=1):
        link = _clean(item.get("link"))
        domain = _domain(link)
        if not domain:
            continue
        organic.append({
            "domain": domain, "url": link, "title": _clean(item.get("title")),
            "snippet": _clean(item.get("snippet")), "position": item.get("position", index),
            "ad_text": "", "advertiser": "", "display_url": domain,
        })
    ads = []
    ad_items = (result.get("ads") or []) + (result.get("top_ads") or []) + (result.get("bottom_ads") or [])
    seen_ads: set[str] = set()
    for index, item in enumerate(ad_items, start=1):
        link = _clean(item.get("link") or item.get("tracking_link"))
        domain = _domain(link)
        if not domain or link in seen_ads:
            continue
        seen_ads.add(link)
        ads.append({
            "domain": domain, "url": link, "title": _clean(item.get("title")),
            "snippet": _clean(item.get("description")),
            "ad_text": " ".join(filter(None, [_clean(item.get("title")), _clean(item.get("description"))])),
            "advertiser": _clean(item.get("displayed_link") or item.get("source")),
            "display_url": _clean(item.get("displayed_link") or domain),
            "position": item.get("position", index),
        })
    return {
        "provider": "serpapi_google",
        "http_status": result.get("_http_status"),
        "organic": organic[:100], "ads": ads[:50],
        "raw_result_count": len(organic) + len(ads),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "warnings": [],
    }



def fetch_google_serper(*, query: str, location: str, country_code: str,
                        language: str, api_key: str) -> dict[str, Any]:
    """Fetch Google SERP through Serper and normalize it to the shared snapshot schema."""
    if not api_key:
        raise SerpProviderError("Для Google задайте SERPER_API_KEY.")
    payload: dict[str, Any] = {
        "q": str(query),
        "gl": str(country_code or "ru").lower(),
        "hl": str(language or "ru").split("-")[0],
        "num": 10,
    }
    # Serper supports location customization; keep the configured target location
    # so city-level targets do not silently become country-only checks.
    if str(location or "").strip():
        payload["location"] = str(location).strip()
    result = _http_json(
        "https://google.serper.dev/search",
        method="POST",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        payload=payload,
        timeout=45,
    )
    if result.get("error"):
        raise _provider_error(result, "Serper Google API вернул ошибку")
    organic: list[dict[str, Any]] = []
    for index, item in enumerate(result.get("organic") or [], start=1):
        link = _clean(item.get("link"))
        domain = _domain(link)
        if not domain:
            continue
        organic.append({
            "domain": domain, "url": link, "title": _clean(item.get("title")),
            "snippet": _clean(item.get("snippet")), "position": item.get("position", index),
            "ad_text": "", "advertiser": "", "display_url": domain,
        })
    ads: list[dict[str, Any]] = []
    seen_ads: set[str] = set()
    for index, item in enumerate(result.get("ads") or [], start=1):
        link = _clean(item.get("link") or item.get("trackingLink") or item.get("tracking_link"))
        domain = _domain(link)
        if not domain or link in seen_ads:
            continue
        seen_ads.add(link)
        title = _clean(item.get("title"))
        description = _clean(item.get("description") or item.get("snippet"))
        displayed = _clean(item.get("displayedLink") or item.get("displayed_link") or domain)
        ads.append({
            "domain": domain, "url": link, "title": title,
            "snippet": description, "ad_text": " ".join(filter(None, [title, description])),
            "advertiser": displayed, "display_url": displayed,
            "position": item.get("position", index),
        })
    return {
        "provider": "serper_google",
        "http_status": result.get("_http_status"),
        "organic": organic[:100], "ads": ads[:50],
        "raw_result_count": len(organic) + len(ads),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "warnings": [],
        "provider_metadata": {
            "search_parameters": result.get("searchParameters") or {},
            "ads_field_present": "ads" in result,
        },
    }



def _secret_value(secrets: Any, key: str) -> str:
    try:
        value = secrets.get(key, "")
    except Exception:
        value = ""
    return str(value or os.getenv(key, ""))



def get_google_provider_name(secrets: Any) -> str:
    """Use XMLstock for Google; legacy Serper/SerpApi settings cannot reroute requests."""
    configured = _secret_value(secrets, "GOOGLE_SERP_PROVIDER").strip().lower()
    if configured and configured not in {"xmlstock", "serper", "serpapi"}:
        raise SerpProviderError(
            "GOOGLE_SERP_PROVIDER допускает только пустое значение или xmlstock."
        )
    # Ignore legacy serper/serpapi values deliberately: no fallback is permitted.
    return "xmlstock"



def fetch_target_serp(target: dict[str, Any], secrets: Any) -> dict[str, Any]:
    engine = str(target.get("search_engine") or "").lower()
    if engine == "yandex":
        provider_name = get_yandex_provider_name(secrets)
        if provider_name == "xmlstock":
            return fetch_yandex_xmlstock(
                query=target["keyword"],
                region_id=str(target.get("provider_region_id") or ""),
                location_name=str(target.get("location_name") or ""),
                user_id=_secret_value(secrets, "XMLSTOCK_USER_ID"),
                api_key=_secret_value(secrets, "XMLSTOCK_API_KEY"),
                ads=True,
            )
        return fetch_yandex_search(
            query=target["keyword"],
            region_id=str(target.get("provider_region_id") or ""),
            location_name=str(target.get("location_name") or ""),
            api_key=_secret_value(secrets, "YANDEX_SEARCH_API_KEY"),
            folder_id=_secret_value(secrets, "YANDEX_SEARCH_FOLDER_ID"),
        )
    if engine == "google":
        provider_name = get_google_provider_name(secrets)
        if provider_name == "xmlstock":
            return fetch_google_xmlstock(
                query=target["keyword"],
                region_id=str(target.get("provider_region_id") or ""),
                location_name=str(target.get("location_name") or ""),
                user_id=_secret_value(secrets, "XMLSTOCK_USER_ID"),
                api_key=_secret_value(secrets, "XMLSTOCK_API_KEY"),
                language=target.get("language") or "ru",
                device=target.get("device") or "desktop",
                domain=target.get("google_domain") or target.get("country_code") or "ru",
            )
        location_name = str(target.get("location_name") or "")
        location = SERPAPI_LOCATION_FALLBACKS.get(location_name.strip().lower(), location_name)
        if provider_name == "serper":
            return fetch_google_serper(
                query=target["keyword"], location=location,
                country_code=target.get("country_code") or "ru",
                language=target.get("language") or "ru",
                api_key=_secret_value(secrets, "SERPER_API_KEY"),
            )
        return fetch_google_serpapi(
            query=target["keyword"], location=location,
            country_code=target.get("country_code") or "ru",
            language=target.get("language") or "ru",
            api_key=_secret_value(secrets, "SERPAPI_API_KEY"),
        )
    raise SerpProviderError(f"Поисковая система «{engine}» не поддерживается.")
