from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .site_auditor import _PageParser, _read_url, _robots_policy, _validate_public_url


MAX_COMPETITOR_PAGES_PER_RUN = 20
MIN_CONTENT_WORDS = 120


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_competitor_page_audit_schema(db_path: str | Path) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_competitor_page_audit_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                page_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_competitor_page_audit_pages (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                competitor_domain TEXT NOT NULL,
                page_url TEXT NOT NULL,
                result_position INTEGER,
                result_title TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                http_status INTEGER,
                relevance_score INTEGER NOT NULL DEFAULT 0,
                report_json TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES serp_competitor_page_audit_runs(run_id)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_page_audit_target "
            "ON serp_competitor_page_audit_pages(target_id, checked_at)"
        )


def fetch_competitor_page(url: str) -> dict[str, Any]:
    """Fetch only the exact public SERP URL; respect robots and bounded shared fetch limits."""
    safe_url = _validate_public_url(url)
    allowed, robots_note = _robots_policy(safe_url)
    if not allowed:
        return {
            "status": "robots_blocked", "http_status": None, "url": safe_url,
            "robots": robots_note, "title": "", "description": "", "canonical": "",
            "meta_robots": "", "lang": "", "h1": [], "h2": [], "h3": [], "text": "",
            "word_count": 0,
        }
    page = _read_url(safe_url)
    status_code = int(page.get("status_code") or 0)
    if status_code < 200 or status_code >= 400:
        return {
            "status": "http_error", "http_status": status_code, "url": safe_url,
            "final_url": page.get("final_url", safe_url), "robots": robots_note,
            "title": "", "description": "", "canonical": "", "meta_robots": "",
            "lang": "", "h1": [], "h2": [], "h3": [], "text": "", "word_count": 0,
        }
    content = str(page.get("content") or "")
    content_type = str(page.get("content_type") or "").lower()
    if "html" not in content_type and "<html" not in content.lower():
        return {
            "status": "non_html", "http_status": status_code, "url": safe_url,
            "robots": robots_note, "title": "", "description": "", "canonical": "",
            "meta_robots": "", "lang": "", "h1": [], "h2": [], "h3": [], "text": "",
            "word_count": 0,
        }
    parser = _PageParser()
    parser.feed(content)
    text = parser.text[:30000]
    return {
        "status": "ok", "http_status": status_code, "url": safe_url,
        "final_url": page.get("final_url", safe_url), "robots": robots_note,
        "title": parser.title, "description": parser.description,
        "canonical": parser.canonical, "meta_robots": parser.robots,
        "lang": parser.lang, "h1": parser.headings["h1"],
        "h2": parser.headings["h2"], "h3": parser.headings["h3"],
        "text": text, "word_count": len(re.findall(r"[а-яa-z0-9]{2,}", text.lower())),
        "truncated": bool(page.get("truncated")),
    }


def _query_terms(query: str) -> list[str]:
    return list(dict.fromkeys(
        token for token in re.findall(r"[а-яa-z0-9]{3,}", str(query or "").lower().replace("ё", "е"))
        if token not in {"для", "или", "как", "при", "это", "над", "под"}
    ))


def analyze_competitor_page(
    page: dict[str, Any], *, keyword: str, result_title: str = "", snippet: str = "",
    position: int | None = None,
) -> dict[str, Any]:
    """Score observable on-page relevance and technical completeness, not Google/Yandex rank factors."""
    if page.get("status") != "ok":
        return {
            "score": None, "matched_terms": [], "missing_terms": _query_terms(keyword),
            "recommendations": ["HTML страницы не получен; это ошибка/ограничение доступа, а не SEO-слабость конкурента."],
            "assessment": "not_assessed",
        }

    terms = _query_terms(keyword)
    title = str(page.get("title") or "")
    description = str(page.get("description") or "")
    headings = " ".join(page.get("h1") or []) + " " + " ".join(page.get("h2") or [])
    body = str(page.get("text") or "")
    searchable = " ".join((title, description, headings, body)).lower().replace("ё", "е")
    matched = [term for term in terms if term in searchable]
    missing = [term for term in terms if term not in matched]
    score = 0
    score += 25 if title else 0
    score += 20 if description else 0
    score += 20 if page.get("h1") else 0
    score += 15 if page.get("canonical") else 0
    score += 20 if terms and len(matched) / len(terms) >= 0.6 else (
        10 if matched else 0
    )
    recommendations: list[str] = []
    if not title:
        recommendations.append("В title не найден заголовок страницы.")
    if not description:
        recommendations.append("Не найден meta description.")
    if not page.get("h1"):
        recommendations.append("Не найден H1.")
    elif len(page.get("h1") or []) > 1:
        recommendations.append("Найдено несколько H1; стоит проверить структуру заголовков.")
    if not page.get("canonical"):
        recommendations.append("Не найден canonical.")
    if "noindex" in str(page.get("meta_robots") or "").lower():
        recommendations.append("Meta robots содержит noindex: страница может быть закрыта от индексации.")
    if int(page.get("word_count") or 0) < MIN_CONTENT_WORDS:
        recommendations.append(
            f"В извлечённом тексте мало содержимого ({int(page.get('word_count') or 0)} слов); "
            "проверить полноту страницы и полезность ответа на запрос."
        )
    if missing:
        recommendations.append("В тексте не обнаружены части поискового запроса: " + ", ".join(missing) + ".")
    if page.get("truncated"):
        recommendations.append("HTML был усечён лимитом чтения; оценка содержимого может быть неполной.")
    if not recommendations:
        recommendations.append("Критичных базовых пробелов по проверенным полям не обнаружено.")

    return {
        "score": score,
        "matched_terms": matched,
        "missing_terms": missing,
        "word_count": int(page.get("word_count") or 0),
        "recommendations": recommendations,
        "assessment": "stronger_on_page_signals" if score >= 70 else (
            "needs_review" if score >= 40 else "weak_on_page_signals"
        ),
        "score_note": (
            "Эвристика полноты базовых on-page сигналов, не прогноз позиции и не оценка алгоритма поисковика."
        ),
        "serp_context": {"position": position, "title": result_title, "snippet": snippet},
    }


def _candidate_observations(
    db_path: str | Path, target: dict[str, Any], observations: list[dict[str, Any]] | None,
    limit: int,
) -> list[dict[str, Any]]:
    if observations is None:
        from .competitor_monitor import list_competitor_observations
        observations = list_competitor_observations(
            db_path, target_id=int(target["target_id"]), limit=2000
        )
    from .snapshot_store import is_owned_site_url

    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in observations:
        if str(row.get("result_type") or "").lower() != "organic":
            continue
        url = str(row.get("page_url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        try:
            if is_owned_site_url(
                db_path, int(target["business_id"]), url,
                target_id=int(target["target_id"]),
            ):
                continue
        except (KeyError, TypeError, ValueError):
            pass
        selected.append(dict(row))
        if len(selected) >= max(1, min(int(limit), MAX_COMPETITOR_PAGES_PER_RUN)):
            break
    return selected


def audit_competitor_pages(
    db_path: str | Path, target: dict[str, Any], *,
    observations: list[dict[str, Any]] | None = None,
    fetcher: Callable[[str], dict[str, Any]] = fetch_competitor_page,
    limit: int = MAX_COMPETITOR_PAGES_PER_RUN,
) -> dict[str, Any]:
    """Manually audit bounded exact organic URLs already present in saved SERP observations."""
    ensure_competitor_page_audit_schema(db_path)
    started = _now()
    candidates = _candidate_observations(db_path, target, observations, limit)
    reports: list[dict[str, Any]] = []
    for row in candidates:
        url = str(row.get("page_url") or "").strip()
        try:
            page = dict(fetcher(url))
        except Exception as exc:
            page = {
                "status": "error", "http_status": None, "url": url,
                "error": f"{type(exc).__name__}: {exc}", "title": "",
                "description": "", "canonical": "", "meta_robots": "",
                "h1": [], "h2": [], "h3": [], "text": "", "word_count": 0,
            }
        analysis = analyze_competitor_page(
            page, keyword=str(target.get("keyword") or ""),
            result_title=str(row.get("result_title") or ""),
            snippet=str(row.get("snippet") or ""),
            position=row.get("position"),
        )
        reports.append({
            "target_id": int(target["target_id"]),
            "competitor_domain": str(row.get("canonical_domain") or ""),
            "page_url": url, "result_position": row.get("position"),
            "result_title": str(row.get("result_title") or ""),
            **page, "analysis": analysis,
        })

    finished = _now()
    status = "success" if reports and all(item.get("status") == "ok" for item in reports) else (
        "partial" if reports else "empty"
    )
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            """INSERT INTO serp_competitor_page_audit_runs
               (target_id, started_at, finished_at, page_count, status)
               VALUES (?, ?, ?, ?, ?)""",
            (int(target["target_id"]), started, finished, len(reports), status),
        )
        run_id = int(cursor.lastrowid)
        for item in reports:
            conn.execute(
                """INSERT INTO serp_competitor_page_audit_pages
                   (run_id, target_id, competitor_domain, page_url, result_position,
                    result_title, status, http_status, relevance_score, report_json, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, int(target["target_id"]), item["competitor_domain"],
                    item["page_url"], item.get("result_position"), item["result_title"],
                    item.get("status", "error"), item.get("http_status"),
                    int(item.get("analysis", {}).get("score") or 0),
                    json.dumps(item, ensure_ascii=False), finished,
                ),
            )
    return {"run_id": run_id, "target_id": int(target["target_id"]),
            "status": status, "reports": reports, "checked_at": finished}


def list_competitor_page_audit_runs(
    db_path: str | Path, *, target_id: int, limit: int = 10,
) -> list[dict[str, Any]]:
    ensure_competitor_page_audit_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT * FROM serp_competitor_page_audit_runs
               WHERE target_id=? ORDER BY run_id DESC LIMIT ?""",
            (int(target_id), max(1, min(int(limit), 100))),
        ).fetchall()
    return [dict(row) for row in rows]


def list_competitor_page_audit_pages(
    db_path: str | Path, *, run_id: int,
) -> list[dict[str, Any]]:
    ensure_competitor_page_audit_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT * FROM serp_competitor_page_audit_pages
               WHERE run_id=? ORDER BY relevance_score ASC, result_position ASC""",
            (int(run_id),),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["report"] = json.loads(item.pop("report_json"))
        result.append(item)
    return result


def render_competitor_page_audit(st: Any, db_path: str | Path, target: dict[str, Any]) -> None:
    """Manual UI for auditing only saved competitor URLs; no SERP provider call is made."""
    target_id = int(target["target_id"])
    with st.expander("Аудит страниц конкурентов", expanded=False):
        st.caption(
            "Проверяются только сохранённые органические URL из выбранного SERP-запроса. "
            "До 20 страниц за один ручной запуск. Собственные домены исключаются; robots.txt "
            "соблюдается. Новые поисковые запросы и платные API не запускаются."
        )
        if st.button("Проверить страницы конкурентов", key=f"zmeelov_competitor_page_audit_{target_id}"):
            with st.spinner("Проверяю сохранённые URL конкурентов…"):
                report = audit_competitor_pages(db_path, target)
            if report["status"] == "empty":
                st.info("Нет сохранённых органических URL конкурентов для выбранного запроса.")
            else:
                st.success(
                    f"Аудит сохранён: {len(report['reports'])} URL · "
                    f"успешно {sum(1 for row in report['reports'] if row.get('status') == 'ok')} · "
                    f"отчёт №{report['run_id']}."
                )
        runs = list_competitor_page_audit_runs(db_path, target_id=target_id, limit=1)
        if not runs:
            st.info("Истории аудита пока нет. Нажмите кнопку выше.")
            return
        latest = runs[0]
        st.caption(
            f"Последний аудит: {latest['finished_at']} · "
            f"статус: {latest['status']} · страниц: {latest['page_count']}"
        )
        pages = list_competitor_page_audit_pages(db_path, run_id=int(latest["run_id"]))
        if pages:
            st.dataframe([{
                "Позиция в выдаче": row["result_position"] or "—",
                "Конкурент": row["competitor_domain"],
                "Страница": row["page_url"],
                "HTTP": row["http_status"] or "—",
                "Получение": row["status"],
                "On-page балл": row["relevance_score"] if row["status"] == "ok" else "—",
                "Оценка": row["report"].get("analysis", {}).get("assessment", "not_assessed"),
                "Title": row["report"].get("title", ""),
                "H1": " | ".join(row["report"].get("h1", [])),
            } for row in pages], use_container_width=True, hide_index=True)
            selected = st.selectbox(
                "Подробный разбор страницы конкурента",
                options=list(range(len(pages))),
                format_func=lambda index: (
                    f"{pages[index]['competitor_domain']} · "
                    f"{pages[index]['page_url']}"
                ),
                key=f"zmeelov_competitor_page_detail_{target_id}",
            )
            detail = pages[selected]["report"]
            st.markdown("**Title:** " + (detail.get("title") or "не найден"))
            st.markdown("**Description:** " + (detail.get("description") or "не найден"))
            st.markdown("**H1:** " + ("; ".join(detail.get("h1", [])) or "не найден"))
            st.markdown("**Canonical:** " + (detail.get("canonical") or "не найден"))
            analysis = detail.get("analysis") or {}
            st.caption(
                f"Совпавшие части запроса: {', '.join(analysis.get('matched_terms', [])) or 'нет'} · "
                f"Не найдены: {', '.join(analysis.get('missing_terms', [])) or 'нет'}"
            )
            for note in analysis.get("recommendations", []):
                st.warning(note)
            if detail.get("error"):
                st.error(detail["error"])
