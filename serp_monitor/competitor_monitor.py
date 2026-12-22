from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _connect(db_path: str | Path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def normalize_domain(value: str) -> str:
    """Return a normalized hostname from a URL or bare domain."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("Укажите URL или домен конкурента.")
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlsplit(candidate)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or "." not in host or any(ch.isspace() for ch in host):
        raise ValueError("Не удалось определить домен. Пример: https://example.ru")
    if re.fullmatch(r"[a-z0-9.-]+", host) is None:
        raise ValueError("Домен содержит недопустимые символы.")
    return host[4:] if host.startswith("www.") else host


def ensure_competitor_schema(db_path: str | Path) -> None:
    from .query_registry import ensure_query_schema

    ensure_query_schema(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitors (
                competitor_id INTEGER PRIMARY KEY AUTOINCREMENT,
                canonical_domain TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL DEFAULT '',
                website TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitor_observations (
                observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                competitor_id INTEGER NOT NULL,
                result_type TEXT NOT NULL CHECK(result_type IN ('organic', 'ad')),
                position INTEGER,
                page_url TEXT NOT NULL DEFAULT '',
                result_title TEXT NOT NULL DEFAULT '',
                snippet TEXT NOT NULL DEFAULT '',
                ad_text TEXT NOT NULL DEFAULT '',
                advertiser_name TEXT NOT NULL DEFAULT '',
                display_url TEXT NOT NULL DEFAULT '',
                checked_at TEXT NOT NULL,
                source TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id),
                FOREIGN KEY (competitor_id) REFERENCES serp_competitors(competitor_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_obs_target_time "
            "ON serp_competitor_observations(target_id, checked_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_obs_competitor_time "
            "ON serp_competitor_observations(competitor_id, checked_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitor_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('success', 'partial', 'error')),
                organic_count INTEGER NOT NULL DEFAULT 0,
                ad_count INTEGER NOT NULL DEFAULT 0,
                checked_at TEXT NOT NULL,
                error_message TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_runs_target_time "
            "ON serp_competitor_runs(target_id, checked_at)"
        )


def upsert_competitor(
    db_path: str | Path,
    *,
    website: str,
    display_name: str = "",
    category: str = "",
    notes: str = "",
    seen_at: str | None = None,
) -> int:
    ensure_competitor_schema(db_path)
    domain = normalize_domain(website)
    clean_url = str(website or "").strip()
    if "://" not in clean_url:
        clean_url = f"https://{clean_url}"
    timestamp = str(seen_at or _now()).strip()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO serp_competitors
                (canonical_domain, display_name, website, category, notes,
                 first_seen_at, last_seen_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(canonical_domain) DO UPDATE SET
                display_name = CASE WHEN excluded.display_name <> ''
                    THEN excluded.display_name ELSE serp_competitors.display_name END,
                website = CASE WHEN excluded.website <> ''
                    THEN excluded.website ELSE serp_competitors.website END,
                category = CASE WHEN excluded.category <> ''
                    THEN excluded.category ELSE serp_competitors.category END,
                notes = CASE WHEN excluded.notes <> ''
                    THEN excluded.notes ELSE serp_competitors.notes END,
                last_seen_at = CASE WHEN excluded.last_seen_at > serp_competitors.last_seen_at
                    THEN excluded.last_seen_at ELSE serp_competitors.last_seen_at END,
                updated_at = excluded.updated_at
            """,
            (domain, str(display_name or "").strip(), clean_url,
             str(category or "").strip(), str(notes or "").strip(),
             timestamp, timestamp, timestamp, timestamp),
        )
        row = conn.execute(
            "SELECT competitor_id FROM serp_competitors WHERE canonical_domain=?",
            (domain,),
        ).fetchone()
        return int(row["competitor_id"])


def record_competitor_observation(
    db_path: str | Path,
    *,
    target_id: int,
    result_type: str,
    website: str,
    position: int | None,
    source: str,
    display_name: str = "",
    page_url: str = "",
    result_title: str = "",
    snippet: str = "",
    ad_text: str = "",
    advertiser_name: str = "",
    display_url: str = "",
    checked_at: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> int:
    kind = str(result_type or "").strip().lower()
    if kind not in {"organic", "ad"}:
        raise ValueError("Тип результата должен быть organic или ad.")
    if position is not None and (isinstance(position, bool) or int(position) < 1):
        raise ValueError("Позиция должна быть положительным целым числом или пустой.")
    source_name = str(source or "").strip()
    if not source_name:
        raise ValueError("Укажите источник наблюдения.")
    ensure_competitor_schema(db_path)
    timestamp = str(checked_at or _now()).strip()
    with _connect(db_path) as conn:
        if not conn.execute(
            "SELECT 1 FROM serp_query_targets WHERE target_id=?", (int(target_id),)
        ).fetchone():
            raise ValueError("Цель мониторинга не найдена.")
    competitor_id = upsert_competitor(
        db_path, website=website, display_name=display_name, seen_at=timestamp
    )
    payload = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO serp_competitor_observations
                (target_id, competitor_id, result_type, position, page_url,
                 result_title, snippet, ad_text, advertiser_name, display_url,
                 checked_at, source, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(target_id), competitor_id, kind,
             int(position) if position is not None else None,
             str(page_url or "").strip(), str(result_title or "").strip(),
             str(snippet or "").strip(), str(ad_text or "").strip(),
             str(advertiser_name or "").strip(), str(display_url or "").strip(),
             timestamp, source_name, payload),
        )
        return int(cursor.lastrowid)


def list_competitors(db_path: str | Path, *, target_id: int | None = None) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    params: list[Any] = [int(target_id) if target_id is not None else None,
                         int(target_id) if target_id is not None else None]
    where = ""
    if target_id is not None:
        where = "WHERE EXISTS (SELECT 1 FROM serp_competitor_observations f WHERE f.competitor_id=c.competitor_id AND f.target_id=?)"
        params.append(int(target_id))
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.*,
                   COUNT(o.observation_id) AS observation_count,
                   SUM(CASE WHEN o.result_type='organic' THEN 1 ELSE 0 END) AS organic_count,
                   SUM(CASE WHEN o.result_type='ad' THEN 1 ELSE 0 END) AS ad_count,
                   MAX(o.checked_at) AS last_observed_at
            FROM serp_competitors c
            LEFT JOIN serp_competitor_observations o ON o.competitor_id=c.competitor_id AND (? IS NULL OR o.target_id=?)
            {where}
            GROUP BY c.competitor_id
            ORDER BY last_observed_at DESC, c.canonical_domain
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_competitor_observations(
    db_path: str | Path, *, target_id: int | None = None, competitor_id: int | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if target_id is not None:
        clauses.append("o.target_id=?")
        params.append(int(target_id))
    if competitor_id is not None:
        clauses.append("o.competitor_id=?")
        params.append(int(competitor_id))
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(int(limit), 2000)))
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT o.*, c.canonical_domain, c.display_name,
                   t.keyword, t.location_name, t.country_code, t.search_engine
            FROM serp_competitor_observations o
            JOIN serp_competitors c ON c.competitor_id=o.competitor_id
            JOIN serp_query_targets t ON t.target_id=o.target_id
            {where}
            ORDER BY o.checked_at DESC, o.observation_id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except (TypeError, ValueError):
            item["metadata"] = {}
        result.append(item)
    return result



def record_competitor_run(
    db_path: str | Path, *, target_id: int, provider: str, status: str,
    organic_count: int = 0, ad_count: int = 0, error_message: str = "",
    checked_at: str | None = None, metadata: dict[str, Any] | None = None,
) -> int:
    ensure_competitor_schema(db_path)
    if status not in {"success", "partial", "error"}:
        raise ValueError("Недопустимый статус запуска мониторинга.")
    timestamp = str(checked_at or _now()).strip()
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO serp_competitor_runs
                (target_id, provider, status, organic_count, ad_count,
                 checked_at, error_message, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(target_id), str(provider), status, max(0, int(organic_count)),
             max(0, int(ad_count)), timestamp, str(error_message or "")[:500],
             json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)),
        )
        return int(cursor.lastrowid)


def list_competitor_runs(
    db_path: str | Path, *, target_id: int, limit: int = 50
) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM serp_competitor_runs
            WHERE target_id=?
            ORDER BY checked_at DESC, run_id DESC LIMIT ?
            """,
            (int(target_id), max(1, min(int(limit), 200))),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except (TypeError, ValueError):
            item["metadata"] = {}
        result.append(item)
    return result


def scan_competitor_target(db_path: str | Path, target: dict[str, Any], secrets: Any) -> dict[str, Any]:
    from .serp_providers import fetch_target_serp

    provider = "yandex_search_api" if target.get("search_engine") == "yandex" else "serpapi_google"
    try:
        snapshot = fetch_target_serp(target, secrets)
        organic_count = 0
        ad_count = 0
        for index, item in enumerate(snapshot.get("organic") or [], start=1):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            record_competitor_observation(
                db_path, target_id=int(target["target_id"]), result_type="organic",
                website=url, position=int(item.get("position") or index),
                source=provider, display_name=str(item.get("title") or ""),
                page_url=url, result_title=str(item.get("title") or ""),
                snippet=str(item.get("snippet") or ""),
                checked_at=snapshot.get("checked_at"),
                metadata={"region_id": snapshot.get("region_id", ""),
                          "provider": provider},
            )
            organic_count += 1
        for index, item in enumerate(snapshot.get("ads") or [], start=1):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            record_competitor_observation(
                db_path, target_id=int(target["target_id"]), result_type="ad",
                website=url, position=int(item.get("position") or index),
                source=provider, display_name=str(item.get("advertiser") or item.get("title") or ""),
                page_url=url, result_title=str(item.get("title") or ""),
                snippet=str(item.get("snippet") or ""),
                ad_text=str(item.get("ad_text") or ""),
                advertiser_name=str(item.get("advertiser") or ""),
                display_url=str(item.get("display_url") or ""),
                checked_at=snapshot.get("checked_at"),
                metadata={"region_id": snapshot.get("region_id", ""),
                          "provider": provider},
            )
            ad_count += 1
        warnings = list(snapshot.get("warnings") or [])
        status = "partial" if warnings else "success"
        record_competitor_run(
            db_path, target_id=int(target["target_id"]), provider=provider,
            status=status, organic_count=organic_count, ad_count=ad_count,
            checked_at=snapshot.get("checked_at"),
            metadata={"warnings": warnings, "raw_result_count": snapshot.get("raw_result_count", 0)},
        )
        return {"status": status, "organic_count": organic_count,
                "ad_count": ad_count, "warnings": warnings}
    except Exception as exc:
        # Keep provider details short; never persist credentials or request headers.
        message = str(exc)[:500]
        record_competitor_run(
            db_path, target_id=int(target["target_id"]), provider=provider,
            status="error", error_message=message,
        )
        raise




def import_chatgpt_snapshot(
    db_path: str | Path, target: dict[str, Any], payload: str | dict[str, Any]
) -> dict[str, Any]:
    """Import a structured, ChatGPT-assisted SERP observation for one configured target.

    This is an assisted/manual source, not a claim that ChatGPT queried the provider's
    canonical SERP endpoint or measured a reproducible rank.
    """
    if isinstance(payload, str):
        try:
            data = json.loads(payload)
        except (TypeError, ValueError) as exc:
            raise ValueError("Не удалось прочитать JSON. Проверьте формат снимка.") from exc
    elif isinstance(payload, dict):
        data = payload
    else:
        raise ValueError("Снимок должен быть JSON-объектом.")

    if not isinstance(data, dict):
        raise ValueError("Корневой элемент снимка должен быть JSON-объектом.")

    expected = {
        "query": str(target.get("keyword") or "").strip(),
        "location": str(target.get("location_name") or "").strip(),
        "country_code": str(target.get("country_code") or "").strip().upper(),
        "search_engine": str(target.get("search_engine") or "").strip().lower(),
    }
    supplied = {
        "query": str(data.get("query") or "").strip(),
        "location": str(data.get("location") or "").strip(),
        "country_code": str(data.get("country_code") or "").strip().upper(),
        "search_engine": str(data.get("search_engine") or "").strip().lower(),
    }
    for field, expected_value in expected.items():
        if supplied[field] and supplied[field] != expected_value:
            raise ValueError(
                f"Снимок относится к другой цели: поле «{field}» не совпадает "
                "с выбранным запросом/регионом."
            )
    if supplied["search_engine"] and supplied["search_engine"] not in {"yandex", "google"}:
        raise ValueError("Поисковая система должна быть yandex или google.")

    checked_at = str(data.get("checked_at") or _now()).strip()
    try:
        datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Дата checked_at должна быть в формате ISO 8601.") from exc

    source = "chatgpt_assisted"
    counts = {"organic": 0, "ad": 0}
    prepared: list[dict[str, Any]] = []
    for result_type, key in (("organic", "organic"), ("ad", "ads")):
        items = data.get(key) or []
        if not isinstance(items, list):
            raise ValueError(f"Поле «{key}» должно быть массивом.")
        if len(items) > 100:
            raise ValueError(f"В поле «{key}» допускается не более 100 результатов.")
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Элемент {index} в «{key}» должен быть объектом.")
            url = str(item.get("url") or item.get("link") or "").strip()
            if not url:
                continue
            normalize_domain(url)
            try:
                position = int(item.get("position", index))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Некорректная позиция в «{key}», элемент {index}.") from exc
            if position < 1:
                raise ValueError(f"Позиция в «{key}» должна быть положительной.")
            prepared.append({
                "result_type": result_type,
                "url": url,
                "position": position,
                "title": str(item.get("title") or "").strip(),
                "snippet": str(item.get("snippet") or item.get("description") or "").strip(),
                "advertiser": str(item.get("advertiser") or item.get("advertiser_name") or "").strip(),
                "ad_text": str(item.get("ad_text") or "").strip(),
                "display_url": str(item.get("display_url") or "").strip(),
            })
            counts[result_type] += 1

    if counts["organic"] + counts["ad"] == 0:
        raise ValueError("В снимке нет результатов с корректными URL.")

    for item in prepared:
        advertiser = item["advertiser"]
        title = item["title"]
        record_competitor_observation(
            db_path,
            target_id=int(target["target_id"]),
            result_type=item["result_type"],
            website=item["url"],
            position=item["position"],
            source=source,
            display_name=advertiser or title,
            page_url=item["url"],
            result_title=title,
            snippet=item["snippet"],
            ad_text=item["ad_text"],
            advertiser_name=advertiser,
            display_url=item["display_url"],
            checked_at=checked_at,
            metadata={
                "collection_method": "chatgpt_assisted_import",
                "search_engine": expected["search_engine"],
                "query": expected["query"],
                "location": expected["location"],
                "country_code": expected["country_code"],
                "rank_reliability": "unverified_assistant_observation",
            },
        )

    record_competitor_run(
        db_path,
        target_id=int(target["target_id"]),
        provider=source,
        status="partial",
        organic_count=counts["organic"],
        ad_count=counts["ad"],
        checked_at=checked_at,
        metadata={
            "collection_method": "chatgpt_assisted_import",
            "search_engine": expected["search_engine"],
            "query": expected["query"],
            "location": expected["location"],
            "country_code": expected["country_code"],
            "warning": "Ассистированный снимок; не является воспроизводимым замером позиции API.",
        },
    )
    return {
        "status": "partial",
        "organic_count": counts["organic"],
        "ad_count": counts["ad"],
        "source": source,
        "warning": "Снимок ChatGPT сохранён как вспомогательное наблюдение, не как подтверждённая позиция SERP API.",
    }

def _configured_secret(st, key: str) -> str:
    try:
        value = st.secrets.get(key, "")
    except Exception:
        value = ""
    return str(value or os.getenv(key, ""))


def render_competitor_monitor(st, db_path: str | Path) -> None:
    from .query_registry import list_query_targets

    ensure_competitor_schema(db_path)
    st.markdown("### Конкурентная разведка")
    st.caption(
        "Единая история сайтов и рекламных объявлений, обнаруженных по конкретным "
        "поисковым запросам, регионам и поисковикам."
    )
    targets = list_query_targets(db_path, include_inactive=True)
    if not targets:
        st.info("Сначала создайте поисковые цели в реестре Змеелова.")
        return
    target_ids = [row["target_id"] for row in targets]
    selected_target_id = st.selectbox(
        "Поисковый запрос для анализа",
        options=target_ids,
        format_func=lambda value: next(
            f'{row["business_name"]}: {row["keyword"]} · {row["location_name"]} · {row["search_engine"].title()}'
            for row in targets if row["target_id"] == value
        ),
        key="zmeelov_competitor_target",
    )
    selected_target = next(row for row in targets if row["target_id"] == selected_target_id)
    st.markdown("#### Автоматический сбор поисковой выдачи")
    engine = str(selected_target.get("search_engine") or "").lower()
    if engine == "yandex":
        st.info(
            "Источник: официальный Yandex Search API. Он возвращает HTML поисковой выдачи, "
            "в котором могут присутствовать органические результаты и рекламные блоки. "
            "Синхронный запрос платный: ориентир для российского тарифа — 488 ₽ за 1 000 запросов. "
            "Один запуск ниже выполняет один поисковый запрос."
        )
        yandex_confirmed = st.checkbox(
            "Подтверждаю один платный запрос к Yandex Search API",
            key=f"zmeelov_yandex_cost_{selected_target_id}",
        )
        ready = bool(
            _configured_secret(st, "YANDEX_SEARCH_API_KEY")
            and _configured_secret(st, "YANDEX_SEARCH_FOLDER_ID")
        )
        st.caption("Ключ: " + ("настроен" if _configured_secret(st, "YANDEX_SEARCH_API_KEY") else "не настроен")
                    + " · Каталог: " + ("настроен" if _configured_secret(st, "YANDEX_SEARCH_FOLDER_ID") else "не настроен")
                    + " · Региональный ID: " + (str(selected_target.get("provider_region_id") or "не задан") if selected_target.get("provider_region_id") else "не задан"))
        can_scan = ready and yandex_confirmed
    else:
        st.info(
            "Источник: SerpApi для Google. У провайдера есть бесплатный тариф до 250 поисков в месяц; "
            "платный тариф не включаем. После исчерпания бесплатной квоты сбор остановится с ошибкой."
        )
        google_ready = bool(_configured_secret(st, "SERPAPI_API_KEY"))
        st.caption("API-ключ SerpApi: " + ("настроен" if google_ready else "не настроен"))
        can_scan = google_ready
    if st.button(
        "Снять реальный снимок выдачи сейчас",
        key=f"zmeelov_live_scan_{selected_target_id}",
        disabled=not can_scan,
    ):
        try:
            result = scan_competitor_target(db_path, selected_target, st.secrets)
            st.success(
                f"Снимок сохранён: органика — {result['organic_count']}, "
                f"реклама — {result['ad_count']}."
            )
            for warning in result.get("warnings", []):
                st.warning(warning)
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
    if not can_scan:
        st.caption(
            "Сбор пока не активен: настройте ключи источника. Для Яндекса также требуется "
            "подтвердить стоимость одного запроса перед запуском."
        )

    with st.expander("Импорт снимка из ChatGPT"):
        st.caption(
            "Вставьте структурированный JSON, подготовленный по результатам поисковой проверки. "
            "Импорт сохраняет сайты и объявления в общую историю, но помечает источник как "
            "ассистированный: позиции не считаются подтверждённым замером API."
        )
        with st.form("zmeelov_chatgpt_snapshot_import"):
            chatgpt_json = st.text_area(
                "JSON снимка выдачи",
                height=220,
                placeholder='{"query":"ремонт телевизора в Армавире","location":"Армавир","country_code":"RU","search_engine":"yandex","organic":[{"position":1,"url":"https://example.ru","title":"Пример"}],"ads":[]}',
            )
            import_submitted = st.form_submit_button("Импортировать снимок ChatGPT")
        if import_submitted:
            try:
                imported = import_chatgpt_snapshot(db_path, selected_target, chatgpt_json)
                st.success(
                    f"Импортировано: органика — {imported['organic_count']}, "
                    f"реклама — {imported['ad_count']}."
                )
                st.warning(imported["warning"])
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    with st.expander("Добавить наблюдение / проверить структуру вручную"):
        st.caption("Используйте для тестовой записи или переноса уже полученного снимка выдачи.")
        with st.form("zmeelov_competitor_observation_form"):
            result_type = st.selectbox(
                "Тип результата", options=["organic", "ad"],
                format_func=lambda value: "Органическая выдача" if value == "organic" else "Реклама",
            )
            website = st.text_input("Сайт конкурента", placeholder="https://example.ru")
            display_name = st.text_input("Название конкурента / рекламодателя")
            position = st.number_input("Позиция в соответствующем блоке", min_value=1, max_value=1000, value=1)
            page_url = st.text_input("URL найденной страницы")
            title = st.text_input("Заголовок результата / объявления")
            snippet = st.text_area("Описание в органической выдаче", height=80)
            ad_text = st.text_area("Текст рекламного объявления", height=80)
            source = st.text_input("Источник снимка", value="manual_import")
            submitted = st.form_submit_button("Сохранить наблюдение")
        if submitted:
            try:
                record_competitor_observation(
                    db_path, target_id=selected_target_id, result_type=result_type,
                    website=website, display_name=display_name, position=int(position),
                    page_url=page_url, result_title=title, snippet=snippet,
                    ad_text=ad_text, advertiser_name=display_name,
                    source=source,
                )
                st.success("Наблюдение сохранено в истории конкурента.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    competitors = list_competitors(db_path, target_id=selected_target_id)
    st.markdown("#### Обнаруженные конкуренты")
    if competitors:
        st.dataframe(
            [{
                "Конкурент": row["display_name"] or row["canonical_domain"],
                "Домен": row["canonical_domain"],
                "Органических появлений": row["organic_count"] or 0,
                "Рекламных появлений": row["ad_count"] or 0,
                "Всего наблюдений": row["observation_count"],
                "Последнее обнаружение": row["last_observed_at"] or "—",
            } for row in competitors],
            use_container_width=True, hide_index=True,
        )
    else:
        st.info("По выбранному запросу наблюдений пока нет.")
    runs = list_competitor_runs(db_path, target_id=selected_target_id)
    st.markdown("#### Запуски мониторинга")
    if runs:
        st.dataframe(
            [{
                "Дата": row["checked_at"],
                "Источник": row["provider"],
                "Статус": row["status"],
                "Органика": row["organic_count"],
                "Реклама": row["ad_count"],
                "Ошибка": row["error_message"],
            } for row in runs],
            use_container_width=True, hide_index=True,
        )
    observations = list_competitor_observations(db_path, target_id=selected_target_id)
    st.markdown("#### История выдачи и рекламных объявлений")
    if observations:
        st.dataframe(
            [{
                "Дата": row["checked_at"],
                "Тип": "Реклама" if row["result_type"] == "ad" else "Органика",
                "Позиция": row["position"] or "—",
                "Конкурент": row["display_name"] or row["canonical_domain"],
                "Домен": row["canonical_domain"],
                "Заголовок": row["result_title"],
                "URL страницы": row["page_url"],
                "Текст рекламы": row["ad_text"],
                "Источник": row["source"],
            } for row in observations],
            use_container_width=True, hide_index=True,
        )
    else:
        st.caption("История будет заполняться после импорта или автоматического сбора снимков выдачи.")
