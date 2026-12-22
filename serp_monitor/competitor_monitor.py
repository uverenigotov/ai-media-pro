from __future__ import annotations

import json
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
    st.warning(
        "Автоматический источник SERP ещё не подключён. Сейчас база, карточки и история готовы; "
        "реальные результаты появятся после подключения источника выдачи. Не выдаём ручные записи за автоматический мониторинг."
    )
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
