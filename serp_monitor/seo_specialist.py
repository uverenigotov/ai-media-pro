"""SEO specialist workflow for Zmeelov: evidence-based, read-only page briefs."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _contains(value: str, phrase: str) -> bool:
    return bool(phrase and phrase.casefold() in value.casefold())


def _page_url(value: str) -> str:
    parsed = urlsplit(_text(value))
    if not parsed.scheme or not parsed.netloc:
        return _text(value).rstrip("/").casefold()
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/") or "/", parsed.query, ""))


def collect_page_position_history(rows: list[Mapping[str, Any]], page_url: str) -> list[dict[str, Any]]:
    """Only exact-URL, owned, measured organic observations; exclude assisted snapshots."""
    target = _page_url(page_url)
    history = []
    for row in rows:
        source = _text(row.get("source") or row.get("method")).lower()
        reliability = _text(row.get("rank_reliability")).lower()
        if not bool(row.get("is_owned")) or "chatgpt" in source or "unverified_assistant" in reliability:
            continue
        if _page_url(str(row.get("url") or row.get("result_url") or "")) != target:
            continue
        try:
            position = int(row.get("position"))
        except (TypeError, ValueError):
            continue
        if position < 1:
            continue
        history.append({
            "checked_at": _text(row.get("checked_at")), "position": position,
            "search_engine": _text(row.get("search_engine")),
            "keyword": _text(row.get("keyword")), "source": _text(row.get("source")),
        })
    history.sort(key=lambda item: item["checked_at"])
    return history[-20:]


def _issues(report: Mapping[str, Any]) -> list[dict[str, str]]:
    status = _text(report.get("status")).lower()
    if status != "ok":
        return [{
            "priority": "P1", "field": "Доступность страницы",
            "problem": _text(report.get("error") or report.get("robots") or status or "Страница не проверена"),
            "recommendation": "Сначала восстановить доступность и повторить аудит; контентные выводы пока ненадёжны.",
        }]
    issues: list[dict[str, str]] = []
    def add(priority: str, field: str, problem: str, recommendation: str) -> None:
        issues.append({"priority": priority, "field": field, "problem": problem, "recommendation": recommendation})
    if "noindex" in _text(report.get("meta_robots")).lower():
        add("P1", "Индексация", "В meta robots обнаружен noindex.",
            "Проверить, должна ли страница участвовать в поиске; снимать noindex только после проверки её назначения.")
    title = _text(report.get("title"))
    if not title:
        add("P1", "Title", "Title отсутствует.", "Добавить уникальный title с целевым запросом и названием проекта.")
    elif len(title) > 65:
        add("P2", "Title", f"Title содержит {len(title)} символов.", "Сократить title, сохранив основной запрос и смысл страницы.")
    description = _text(report.get("description"))
    if not description:
        add("P2", "Meta description", "Description отсутствует.", "Подготовить описание по фактическому содержанию страницы.")
    elif len(description) < 70 or len(description) > 170:
        add("P3", "Meta description", f"Description содержит {len(description)} символов.",
            "Перепроверить длину и полноту; не добавлять неподтверждённые обещания.")
    h1 = report.get("h1") or []
    if not h1:
        add("P1", "H1", "H1 отсутствует.", "Добавить один основной H1, точно отражающий тему страницы.")
    elif len(h1) > 1:
        add("P2", "H1", f"Найдено несколько H1: {len(h1)}.", "Оставить один главный H1; остальные заголовки оформить как H2/H3.")
    if not _text(report.get("canonical")):
        add("P2", "Canonical", "Canonical не обнаружен.", "Проверить канонический URL и указать его, если страница должна индексироваться отдельно.")
    if not (report.get("h2") or []):
        add("P3", "Структура H2", "Подзаголовки H2 не обнаружены.", "Разделить содержание на логические блоки с описательными H2.")
    health = report.get("page_health") if isinstance(report.get("page_health"), Mapping) else {}
    try:
        word_count = int(health.get("word_count") or 0)
    except (TypeError, ValueError):
        word_count = 0
    if word_count < 100:
        add("P2", "Содержание", f"В индексируемом тексте меньше 100 слов ({word_count}).",
            "Проверить полноту ответа на запрос; дополнять только полезной и достоверной информацией.")
    relevance = report.get("relevance") if isinstance(report.get("relevance"), Mapping) else {}
    try:
        relevance_score = int(relevance.get("score")) if relevance.get("score") is not None else None
    except (TypeError, ValueError):
        relevance_score = None
    if relevance_score is not None and relevance_score < 30:
        add("P1", "Релевантность", "Низкое тематическое совпадение по эвристике проекта.",
            "Сверить назначение страницы с запросом и усилить ответ без искусственного повторения ключевых слов.")
    for duplicate in report.get("duplicate_matches") or []:
        add("P2", "Дублирование", f"Высокое текстовое сходство с {_text(duplicate.get('url'))}.",
            "Развести назначение страниц и запросы либо объединить действительно дублирующий контент.")
    for note in report.get("recommendations") or []:
        note = _text(note)
        if note and not any(item["recommendation"] == note for item in issues):
            add("P2", "Замечание аудита", note, note)
    return issues


def build_seo_brief(
    report: Mapping[str, Any], *, keyword: str = "", region: str = "",
    business_name: str = "", search_engine: str = "",
    position_history: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build page-specific proposals only from observed page facts."""
    keyword, region, business_name = _text(keyword), _text(region), _text(business_name)
    title, description = _text(report.get("title")), _text(report.get("description"))
    headings = " | ".join(_text(x) for x in (report.get("h1") or []) if _text(x))
    available = _text(report.get("status")).lower() == "ok"
    phrase = keyword[:1].upper() + keyword[1:] if keyword else ""
    proposed_title = ""
    if available and phrase:
        proposed_title = title if _contains(title, phrase) else (f"{phrase} — {business_name}" if business_name else phrase)
        proposed_title = " ".join(proposed_title.split()[:12])[:65].rstrip(" —-,:;")
    text = _text(report.get("text"))
    source_description = description if len(description) >= 45 else text
    proposed_description = ""
    if available and phrase and source_description:
        sentence = re.split(r"(?<=[.!?])\s+", source_description, maxsplit=1)[0]
        sentence = " ".join(sentence.split()[:22])
        if not _contains(sentence, phrase):
            sentence = f"{keyword}: {sentence}"
        if business_name and not _contains(sentence, business_name):
            sentence = f"{sentence} · {business_name}"
        proposed_description = sentence[:170].rstrip(" ,;:-")
    proposed_h1 = phrase if available and phrase else ""
    changes = []
    if proposed_title and proposed_title != title:
        changes.append({"field": "Title", "before": title or "—", "after": proposed_title,
                        "reason": "Сопоставить заголовок страницы с выбранным поисковым запросом."})
    if proposed_description and proposed_description != description:
        changes.append({"field": "Meta description", "before": description or "—", "after": proposed_description,
                        "reason": "Черновик составлен из текста, уже опубликованного на странице."})
    if proposed_h1 and not _contains(headings, keyword):
        changes.append({"field": "H1", "before": headings or "—", "after": proposed_h1,
                        "reason": "Сделать тему страницы однозначной для посетителя и поисковой системы."})
    health = report.get("page_health") if isinstance(report.get("page_health"), Mapping) else {}
    relevance = report.get("relevance") if isinstance(report.get("relevance"), Mapping) else {}
    return {
        "page_url": _text(report.get("url") or report.get("final_url")),
        "page_status": _text(report.get("status")), "keyword": keyword, "region": region,
        "search_engine": _text(search_engine).lower(), "business_name": business_name,
        "checked_at": _text(report.get("checked_at")), "page_health": dict(health),
        "relevance": dict(relevance),
        "current": {"title": title, "description": description, "h1": headings,
                    "canonical": _text(report.get("canonical")), "robots": _text(report.get("meta_robots"))},
        "proposed": {"title": proposed_title, "description": proposed_description, "h1": proposed_h1},
        "issues": _issues(report), "changes": changes,
        "position_history": [dict(row) for row in (position_history or [])],
        "expected_effect": "Улучшить техническую и содержательную ясность страницы и её соответствие выбранному запросу. Рост позиции или трафика не гарантируется и проверяется отдельным повторным замером.",
        "requires_user_approval": True, "site_write_enabled": False, "mode": "read_only_seo_brief",
    }


def render_seo_specialist(st: Any, db_path: str) -> None:
    """Render the SEO specialist inside the existing Zmeelov screen."""
    from .business_registry import list_businesses, list_business_sites
    from .query_registry import list_query_targets
    from .site_auditor import list_site_audit_pages, list_site_audit_runs
    from .analytics_adapter import collect_analytics_sources

    st.divider()
    st.markdown("### 🧭 SEO-специалист")
    st.caption("Связывает запрос с конкретной страницей, разбирает аудит и готовит предложения по Title, Description и H1. В этой версии сайт не изменяется.")
    businesses = list_businesses(db_path, include_inactive=False)
    if not businesses:
        st.info("Сначала добавьте проект в реестр Змеелова.")
        return
    business_map = {f"{x['name']} · {x.get('region') or 'регион не указан'}": x for x in businesses}
    business_label = st.selectbox("Проект SEO-работ", list(business_map), key="zmeelov_seo_business")
    business = business_map[business_label]
    business_id = int(business["business_id"])
    targets = [x for x in list_query_targets(db_path, include_inactive=False) if int(x.get("business_id") or 0) == business_id]
    sites = list_business_sites(db_path, business_id=business_id)
    if not sites:
        st.info("Для проекта не зарегистрирован сайт. Добавьте его в блоке «Аудит сайтов».")
        return
    site_map = {f"{x['url']} · {x.get('label') or 'сайт'}": x for x in sites}
    site_label = st.selectbox("Сайт", list(site_map), key="zmeelov_seo_site")
    site = site_map[site_label]
    target_map = {"Без привязки к поисковой фразе": None}
    for item in targets:
        target_map[f"{item['keyword']} · {item['location_name']} · {item['search_engine']}"] = item
    target_label = st.selectbox("Целевой поисковый запрос", list(target_map), key="zmeelov_seo_target")
    target = target_map[target_label]

    latest_pages, latest_run = [], None
    for run in list_site_audit_runs(db_path, limit=30):
        rows = [x for x in list_site_audit_pages(db_path, int(run["run_id"])) if int(x.get("site_id") or 0) == int(site["site_id"])]
        if rows:
            latest_pages, latest_run = rows, run
            break
    if not latest_pages:
        st.warning("Для выбранного сайта ещё нет аудита. Запустите «Проверить выбранные сайты» выше.")
        return
    candidates = []
    for row in latest_pages:
        report = dict(row.get("report") or {})
        report.setdefault("url", row.get("url", ""))
        report.setdefault("checked_at", row.get("checked_at", ""))
        candidates.append({"kind": "Главная", "url": report.get("url") or row.get("url"), "report": report})
        for inner in report.get("internal_pages") or []:
            item = dict(inner)
            item.setdefault("checked_at", row.get("checked_at", ""))
            candidates.append({"kind": "Внутренняя", "url": item.get("url", ""), "report": item})
    candidates = [x for x in candidates if _text(x.get("url"))]
    if not candidates:
        st.warning("В последнем аудите нет доступных URL страниц.")
        return
    page_map = {f"{x['kind']} · {x['url']}": x for x in candidates}
    page_label = st.selectbox("Страница для оптимизации", list(page_map), key="zmeelov_seo_page")
    page = page_map[page_label]
    st.caption(f"Аудит от {latest_run.get('finished_at', '—')} · статус: {latest_run.get('status', '—')}.")
    if st.button("Сформировать SEO-задание", key="zmeelov_seo_build", type="primary"):
        history = []
        if target:
            try:
                sources = collect_analytics_sources(
                    db_path, business_id=business_id, target_id=int(target["target_id"]),
                    site_id=int(site["site_id"]), keyword=str(target.get("keyword") or ""),
                    region=str(target.get("location_name") or ""),
                    search_engine=str(target.get("search_engine") or ""),
                )
                history = collect_page_position_history(sources.get("serp_rows") or [], str(page["url"]))
            except Exception:
                history = []
        brief = build_seo_brief(
            page["report"], keyword=str((target or {}).get("keyword") or ""),
            region=str((target or {}).get("location_name") or business.get("region") or ""),
            business_name=str(business.get("name") or ""),
            search_engine=str((target or {}).get("search_engine") or ""), position_history=history,
        )
        brief["selection_key"] = "|".join((str(business_id), str(site["site_id"]), str(page["url"]), str((target or {}).get("target_id") or "")))
        st.session_state["zmeelov_seo_specialist_brief"] = brief

    brief = st.session_state.get("zmeelov_seo_specialist_brief")
    expected_key = "|".join((str(business_id), str(site["site_id"]), str(page["url"]), str((target or {}).get("target_id") or "")))
    if not brief or brief.get("selection_key") != expected_key:
        st.info("Выберите проект, запрос и страницу, затем сформируйте SEO-задание.")
        return
    health = brief.get("page_health") or {}
    cols = st.columns(3)
    cols[0].metric("On-page оценка", health.get("score") if health.get("score") is not None else "—")
    cols[1].metric("Статус страницы", health.get("level") or brief.get("page_status") or "—")
    cols[2].metric("Проблем найдено", len(brief.get("issues") or []))
    st.markdown("#### Органическая позиция выбранной страницы")
    history = brief.get("position_history") or []
    if history:
        st.metric("Последняя измеренная позиция", history[-1]["position"])
        st.dataframe(history, use_container_width=True, hide_index=True)
        st.caption("Только измеренные наблюдения собственного URL; GPT-assisted снимки исключены.")
    else:
        st.caption("Для точного URL нет сохранённых измеренных позиций по выбранной фразе. Это не означает позицию 0 или отсутствие сайта в поиске.")
    st.markdown("#### Текущие элементы страницы")
    st.dataframe([{"Поле": label, "Текущее значение": brief["current"].get(key) or "—"} for label, key in [
        ("Title", "title"), ("Meta description", "description"), ("H1", "h1"),
        ("Canonical", "canonical"), ("Robots", "robots")]], use_container_width=True, hide_index=True)
    st.markdown("#### Что обнаружено")
    if brief["issues"]:
        st.dataframe(brief["issues"], use_container_width=True, hide_index=True)
    else:
        st.success("По текущему аудиту явных on-page проблем не обнаружено.")
    st.markdown("#### Предлагаемые изменения")
    if brief["changes"]:
        st.dataframe(brief["changes"], use_container_width=True, hide_index=True)
        for change in brief["changes"]:
            st.markdown(f"**{change['field']} — вариант для проверки**")
            st.code(change["after"], language="text")
    else:
        st.info("Для выбранной страницы и запроса нет готовых текстовых предложений.")
    st.markdown("#### Ожидаемый эффект")
    st.write(brief["expected_effect"])
    st.warning("Это план и черновики, а не опубликованные изменения. Запись на сайт отключена; внедрение потребует проверки и отдельного подтверждения.")
