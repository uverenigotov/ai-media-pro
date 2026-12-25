from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


STOPWORDS = {
    "для", "или", "как", "что", "это", "при", "над", "под", "без", "через",
    "после", "перед", "где", "когда", "есть", "быть", "ваш", "ваша", "наши",
    "наш", "его", "ее", "они", "мы", "вы", "все", "так", "уже", "еще",
    "сам", "самый", "также", "можно", "нужно", "цена", "цены", "отзывы",
    "официальный", "официальная", "главная", "страница",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_phrase(value: str) -> str:
    return " ".join(re.findall(r"[а-яa-z0-9]{3,}", str(value or "").lower().replace("ё", "е")))


def _candidate_phrases(text: str) -> set[str]:
    tokens = re.findall(r"[а-яa-z0-9]{3,}", str(text or "").lower().replace("ё", "е"))
    found: set[str] = set()
    for size in (2, 3, 4):
        for index in range(0, len(tokens) - size + 1):
            words = tokens[index:index + size]
            if words[0] in STOPWORDS or words[-1] in STOPWORDS:
                continue
            if all(word in STOPWORDS for word in words):
                continue
            phrase = " ".join(words)
            if len(phrase) >= 8:
                found.add(phrase)
    return found


def ensure_query_discovery_schema(db_path: str | Path) -> None:
    from .query_registry import ensure_query_schema
    from .snapshot_store import ensure_serp_snapshot_schema

    ensure_query_schema(db_path)
    ensure_serp_snapshot_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_query_suggestions (
                suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
                business_id INTEGER NOT NULL,
                source_target_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                location_name TEXT NOT NULL,
                country_code TEXT NOT NULL DEFAULT '',
                search_engine TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'ru',
                evidence_score INTEGER NOT NULL DEFAULT 0,
                evidence_count INTEGER NOT NULL DEFAULT 0,
                distinct_domains INTEGER NOT NULL DEFAULT 0,
                distinct_snapshots INTEGER NOT NULL DEFAULT 0,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'new',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE (business_id, source_target_id, keyword)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_serp_query_suggestions_business "
            "ON serp_query_suggestions(business_id, status, evidence_score DESC)"
        )


def discover_query_suggestions(
    db_path: str | Path,
    target: dict[str, Any],
    *,
    snapshot_limit: int = 100,
) -> list[dict[str, Any]]:
    """Extract evidence-backed phrase candidates from stored successful API SERP snapshots only."""
    from .query_registry import list_query_targets
    from .snapshot_store import list_serp_snapshots

    ensure_query_discovery_schema(db_path)
    target_id = int(target["target_id"])
    business_id = int(target["business_id"])
    snapshots = list_serp_snapshots(db_path, target_id, limit=snapshot_limit)
    snapshots = [
        item for item in snapshots
        if item.get("status") == "success"
        and item.get("reliability") == "provider_measured"
    ]
    existing = {
        _normalize_phrase(row.get("keyword", ""))
        for row in list_query_targets(db_path, business_id=business_id, include_inactive=True)
    }
    source_query = _normalize_phrase(target.get("keyword", ""))
    evidence: dict[str, dict[str, Any]] = {}

    for snapshot in snapshots:
        snapshot_id = str(snapshot.get("snapshot_id") or "")
        captured_at = str(snapshot.get("captured_at") or "")
        for result in snapshot.get("results") or []:
            if result.get("result_type") != "organic":
                continue
            url = str(result.get("result_url") or "").strip()
            domain = str(result.get("domain") or "").strip().lower()
            if not url:
                continue
            text = " ".join((
                str(result.get("result_title") or ""),
                str(result.get("snippet") or ""),
            ))
            for phrase in _candidate_phrases(text):
                if phrase == source_query or phrase in existing:
                    continue
                if len(phrase.split()) < 2:
                    continue
                item = evidence.setdefault(phrase, {
                    "urls": set(), "domains": set(), "snapshots": set(),
                    "sources": [], "occurrences": 0,
                })
                item["urls"].add(url)
                if domain:
                    item["domains"].add(domain)
                if snapshot_id:
                    item["snapshots"].add(snapshot_id)
                item["occurrences"] += 1
                if len(item["sources"]) < 12:
                    item["sources"].append({
                        "domain": domain, "url": url,
                        "title": str(result.get("result_title") or "")[:240],
                        "snippet": str(result.get("snippet") or "")[:360],
                        "snapshot_id": snapshot_id, "captured_at": captured_at,
                    })

    candidates: list[dict[str, Any]] = []
    checked_at = _now()
    with sqlite3.connect(db_path) as conn:
        for phrase, item in evidence.items():
            domain_count = len(item["domains"])
            snapshot_count = len(item["snapshots"])
            url_count = len(item["urls"])
            # Require repeated evidence; one isolated title/snippet is not a candidate.
            if url_count < 2 or (domain_count < 2 and snapshot_count < 2):
                continue
            score = min(
                100,
                domain_count * 15 + snapshot_count * 8 + min(item["occurrences"], 8) * 3,
            )
            source = {
                "domains": sorted(item["domains"]),
                "snapshots": sorted(item["snapshots"]),
                "urls": sorted(item["urls"])[:12],
                "evidence": item["sources"],
                "scoring_note": "Относительный балл по повторяемости SERP-упоминаний; не является частотностью или объёмом спроса.",
            }
            conn.execute("""
                INSERT INTO serp_query_suggestions
                    (business_id, source_target_id, keyword, location_name, country_code,
                     search_engine, language, evidence_score, evidence_count,
                     distinct_domains, distinct_snapshots, evidence_json, status,
                     first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
                ON CONFLICT(business_id, source_target_id, keyword) DO UPDATE SET
                    evidence_score=excluded.evidence_score,
                    evidence_count=excluded.evidence_count,
                    distinct_domains=excluded.distinct_domains,
                    distinct_snapshots=excluded.distinct_snapshots,
                    evidence_json=excluded.evidence_json,
                    last_seen_at=excluded.last_seen_at
            """, (
                business_id, target_id, phrase, str(target.get("location_name") or ""),
                str(target.get("country_code") or ""), str(target.get("search_engine") or ""),
                str(target.get("language") or "ru"), score, item["occurrences"],
                domain_count, snapshot_count, json.dumps(source, ensure_ascii=False),
                checked_at, checked_at,
            ))
            candidates.append({
                "keyword": phrase, "evidence_score": score,
                "evidence_count": item["occurrences"],
                "distinct_domains": domain_count,
                "distinct_snapshots": snapshot_count,
                "source_target_id": target_id,
            })
        conn.commit()
    candidates.sort(key=lambda row: (row["evidence_score"], row["distinct_domains"], row["evidence_count"]), reverse=True)
    return candidates


def list_query_suggestions(
    db_path: str | Path,
    *,
    business_id: int | None = None,
    source_target_id: int | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    ensure_query_discovery_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if business_id is not None:
        clauses.append("business_id=?")
        params.append(int(business_id))
    if source_target_id is not None:
        clauses.append("source_target_id=?")
        params.append(int(source_target_id))
    if status:
        clauses.append("status=?")
        params.append(str(status))
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(int(limit), 500)))
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT * FROM serp_query_suggestions {where} ORDER BY evidence_score DESC, last_seen_at DESC LIMIT ?",
            params,
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
        except (TypeError, ValueError):
            item["evidence"] = {}
        result.append(item)
    return result


def dismiss_query_suggestion(db_path: str | Path, suggestion_id: int) -> None:
    ensure_query_discovery_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE serp_query_suggestions SET status='dismissed', last_seen_at=? WHERE suggestion_id=?",
            (_now(), int(suggestion_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("Предложение поискового запроса не найдено.")


def add_suggestion_as_draft(db_path: str | Path, suggestion_id: int) -> dict[str, Any]:
    """Add a candidate to the query registry as an inactive target; never start monitoring."""
    from .query_registry import list_query_targets, save_query_target

    ensure_query_discovery_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM serp_query_suggestions WHERE suggestion_id=?",
            (int(suggestion_id),),
        ).fetchone()
    if not row:
        raise ValueError("Предложение поискового запроса не найдено.")
    item = dict(row)
    existing = list_query_targets(
        db_path, business_id=int(item["business_id"]), include_inactive=True,
    )
    for target in existing:
        if (
            _normalize_phrase(target.get("keyword", "")) == _normalize_phrase(item["keyword"])
            and target.get("location_name") == item["location_name"]
            and target.get("country_code") == item["country_code"]
            and target.get("search_engine") == item["search_engine"]
            and target.get("language") == item["language"]
        ):
            target_id = int(target["target_id"])
            status = "already_registered"
            break
    else:
        target_id = save_query_target(
            db_path, business_id=int(item["business_id"]), keyword=item["keyword"],
            location_name=item["location_name"], country_code=item["country_code"],
            search_engine=item["search_engine"], language=item["language"],
            is_active=False, project_common=False,
        )
        status = "added_as_draft"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE serp_query_suggestions SET status=?, last_seen_at=? WHERE suggestion_id=?",
            (status, _now(), int(suggestion_id)),
        )
    return {"status": status, "target_id": target_id, "keyword": item["keyword"]}


def render_query_discovery(st, db_path: str | Path, target: dict[str, Any]) -> None:
    with st.expander("Новые перспективные поисковые запросы", expanded=False):
        st.caption(
            "Поиск идёт только по уже сохранённым успешным снимкам Google/Яндекса. "
            "Новых SERP-запросов, платных API и оценки частотности здесь нет. "
            "Кандидаты сначала попадают в предложения; добавление создаёт неактивную цель."
        )
        if st.button("Найти новые фразы в сохранённых снимках", key=f"zmeelov_query_discovery_{target['target_id']}"):
            try:
                found = discover_query_suggestions(db_path, target)
                st.success(f"Найдено новых кандидатов: {len(found)}.")
            except Exception as exc:
                st.error(f"Не удалось проанализировать сохранённые снимки: {type(exc).__name__}: {exc}")
        suggestions = list_query_suggestions(
            db_path, business_id=int(target["business_id"]),
            source_target_id=int(target["target_id"]), status="new",
        )
        if not suggestions:
            st.info("Новых предложений пока нет. Сначала нужны успешные сохранённые SERP-снимки по этой цели.")
            return
        st.dataframe([{
            "Фраза-кандидат": row["keyword"],
            "Балл доказательств": row["evidence_score"],
            "Упоминаний": row["evidence_count"],
            "Доменов": row["distinct_domains"],
            "Снимков": row["distinct_snapshots"],
            "Регион": row["location_name"],
            "Поиск": row["search_engine"].title(),
        } for row in suggestions], use_container_width=True, hide_index=True)
        options = {
            f'{row["keyword"]} · балл {row["evidence_score"]} · ID {row["suggestion_id"]}': row
            for row in suggestions
        }
        selected_label = st.selectbox(
            "Предложение для просмотра", list(options),
            key=f"zmeelov_query_suggestion_detail_{target['target_id']}",
        )
        selected = options[selected_label]
        st.caption(
            f"Бизнес ID: {selected['business_id']} · Источник: цель ID {selected['source_target_id']} · "
            f"{selected['location_name']} · {selected['search_engine'].title()}"
        )
        evidence = selected.get("evidence") or {}
        if evidence.get("evidence"):
            st.dataframe(evidence["evidence"][:8], use_container_width=True, hide_index=True)
        left, right = st.columns(2)
        with left:
            if st.button("Добавить как неактивную цель", key=f"zmeelov_query_draft_{selected['suggestion_id']}"):
                try:
                    result = add_suggestion_as_draft(db_path, int(selected["suggestion_id"]))
                    st.success(
                        f"{result['keyword']}: {result['status']} (цель ID {result['target_id']}). "
                        "Мониторинг не активирован."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Не удалось добавить черновик: {type(exc).__name__}: {exc}")
        with right:
            if st.button("Отклонить предложение", key=f"zmeelov_query_dismiss_{selected['suggestion_id']}"):
                dismiss_query_suggestion(db_path, int(selected["suggestion_id"]))
                st.success("Предложение отклонено.")
                st.rerun()
