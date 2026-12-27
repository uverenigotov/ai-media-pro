"""SEO specialist workflow for Zmeelov: evidence-based, read-only page briefs."""
from __future__ import annotations

import json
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



def _content_tokens(value: str) -> list[str]:
    stop = {
        "для", "или", "как", "это", "при", "над", "под", "что", "где", "когда",
        "если", "также", "можно", "нужно", "после", "перед", "через", "более",
        "менее", "ваш", "наши", "этот", "эта", "эти", "его", "ее", "они",
        "the", "and", "for", "with", "from", "this", "that", "your",
    }
    return [
        token for token in re.findall(r"[а-яa-z0-9]{3,}", str(value or "").lower().replace("ё", "е"))
        if token not in stop
    ]


def build_content_optimization_plan(
    own_report: Mapping[str, Any], competitor_pages: list[Mapping[str, Any]], *,
    keyword: str = "", business_name: str = "", region: str = "",
) -> dict[str, Any]:
    """Compare saved, successfully fetched competitor pages and build a source-backed content brief."""
    own_text = _text(own_report.get("text"))
    own_tokens = set(_content_tokens(own_text))
    own_headings = [_text(x) for x in (own_report.get("h1") or []) + (own_report.get("h2") or []) if _text(x)]
    own_heading_tokens = set(_content_tokens(" ".join(own_headings)))
    own_words = len(_content_tokens(own_text))
    valid: list[dict[str, Any]] = []
    for row in competitor_pages:
        if _text(row.get("status")).lower() != "ok":
            continue
        report = row.get("report") if isinstance(row.get("report"), Mapping) else {}
        if _text(report.get("status")).lower() != "ok":
            continue
        analysis = report.get("analysis") if isinstance(report.get("analysis"), Mapping) else {}
        valid.append({"row": dict(row), "report": dict(report), "analysis": dict(analysis)})
    competitor_word_counts = sorted(
        int(item["report"].get("word_count") or item["analysis"].get("word_count") or 0)
        for item in valid
    )
    median_words = None
    if competitor_word_counts:
        middle = len(competitor_word_counts) // 2
        median_words = competitor_word_counts[middle] if len(competitor_word_counts) % 2 else round(
            (competitor_word_counts[middle - 1] + competitor_word_counts[middle]) / 2
        )

    # Repeated competitor H2/H3 themes are candidate topics, never copy-ready text.
    topic_sources: dict[str, dict[str, Any]] = {}
    competitor_term_counts: dict[str, int] = {}
    for item in valid:
        report = item["report"]
        domain = _text(item["row"].get("competitor_domain") or item["row"].get("canonical_domain"))
        headings = (report.get("h2") or []) + (report.get("h3") or [])
        page_seen: set[str] = set()
        for heading in headings:
            heading = _text(heading)
            tokens = _content_tokens(heading)
            if not tokens:
                continue
            key = " ".join(tokens[:7])
            if key not in topic_sources:
                topic_sources[key] = {"heading": heading, "domains": set(), "tokens": set(tokens)}
            topic_sources[key]["domains"].add(domain or "конкурент")
            page_seen.add(key)
        page_tokens = set(_content_tokens(str(report.get("text") or "")))
        for token in page_tokens:
            competitor_term_counts[token] = competitor_term_counts.get(token, 0) + 1

    topic_candidates = []
    for key, item in topic_sources.items():
        tokens = item["tokens"]
        overlap = len(tokens & own_heading_tokens) / max(1, len(tokens))
        if overlap >= 0.6:
            continue
        topic_candidates.append({
            "topic": item["heading"],
            "competitor_count": len(item["domains"]),
            "domains": sorted(item["domains"])[:5],
            "reason": "Тема встречается в заголовках нескольких проверенных страниц конкурентов; на выбранной странице аналогичный раздел не найден.",
        })
    topic_candidates.sort(key=lambda item: (-item["competitor_count"], item["topic"].casefold()))
    topic_candidates = [item for item in topic_candidates if item["competitor_count"] >= 2][:8]

    repeated_terms = [
        {"term": token, "competitor_pages": count}
        for token, count in competitor_term_counts.items()
        if count >= max(2, (len(valid) + 1) // 2) and token not in own_tokens
    ]
    repeated_terms.sort(key=lambda item: (-item["competitor_pages"], item["term"]))
    repeated_terms = repeated_terms[:15]

    comparisons = []
    for item in valid:
        row, report, analysis = item["row"], item["report"], item["analysis"]
        comparisons.append({
            "domain": _text(row.get("competitor_domain") or row.get("canonical_domain")),
            "url": _text(row.get("page_url") or report.get("url")),
            "organic_position": row.get("result_position"),
            "title": _text(report.get("title")),
            "h1": " | ".join(_text(x) for x in (report.get("h1") or [])),
            "h2_count": len(report.get("h2") or []),
            "word_count": int(report.get("word_count") or analysis.get("word_count") or 0),
            "on_page_score": analysis.get("score"),
        })
    comparisons.sort(key=lambda row: (
        row["organic_position"] if isinstance(row["organic_position"], int) else 9999,
        row["domain"],
    ))

    primary = _text(keyword)
    title = _text(own_report.get("title"))
    description = _text(own_report.get("description"))
    h1 = " | ".join(_text(x) for x in (own_report.get("h1") or []))
    sections = []
    if primary:
        sections.append({
            "heading": "Ответ на запрос: " + primary,
            "purpose": "В первых абзацах прямо объяснить, какую задачу решает страница и для кого.",
            "evidence": "Основная поисковая фраза из реестра Змеелова.",
        })
    for item in topic_candidates:
        sections.append({
            "heading": item["topic"],
            "purpose": "Дать самостоятельный полезный ответ, основанный на реальных услугах и фактах проекта; не копировать конкурента.",
            "evidence": item["reason"] + " Конкурентов: " + str(item["competitor_count"]) + ".",
        })
    sections.extend([
        {
            "heading": "Как проходит работа / оказание услуги",
            "purpose": "Описать реальные этапы, сроки и условия. Не указывать сроки или гарантии без подтверждения владельцем бизнеса.",
            "evidence": "Практический блок для ответа на коммерческий запрос; факты нужно подтвердить.",
        },
        {
            "heading": "Стоимость и факторы, влияющие на цену",
            "purpose": "Показать подтверждённые цены либо честно перечислить факторы оценки. Не выдумывать тарифы.",
            "evidence": "Коммерческая полнота страницы; цены требуют подтверждения владельцем.",
        },
        {
            "heading": "Частые вопросы",
            "purpose": "Добавить 3–5 реальных вопросов клиентов и короткие проверяемые ответы.",
            "evidence": "Вопросы следует подтвердить обращениями клиентов или материалами бизнеса.",
        },
        {
            "heading": "Как обратиться / следующий шаг",
            "purpose": "Добавить понятный способ связи и конкретное действие для посетителя.",
            "evidence": "Конверсионный блок; использовать только действующие контакты и каналы проекта.",
        },
    ])
    if not valid:
        sections = sections[:1] + sections[-3:]
    target_range = None
    if median_words:
        target_range = {
            "competitor_median_words": median_words,
            "observed_min_words": min(competitor_word_counts),
            "observed_max_words": max(competitor_word_counts),
            "note": "Справочный диапазон выборки, не норматив и не цель для искусственного увеличения текста.",
        }
    outline = [f"# {primary or h1 or 'Тема страницы'}"]
    for section in sections:
        outline.append(f"## {section['heading']}\n{section['purpose']}")
    return {
        "page_url": _text(own_report.get("url") or own_report.get("final_url")),
        "keyword": primary, "business_name": _text(business_name), "region": _text(region),
        "own_page": {
            "title": title, "description": description, "h1": h1,
            "word_count": own_words, "h2": [_text(x) for x in (own_report.get("h2") or [])],
        },
        "competitor_count": len(valid), "competitor_comparison": comparisons,
        "competitor_word_reference": target_range,
        "content_gaps": repeated_terms, "recommended_sections": sections,
        "draft_outline": "\n\n".join(outline),
        "limitations": [
            "Сравнение основано только на сохранённых и успешно загруженных URL из органической выдачи выбранного запроса.",
            "On-page баллы и объём текста не являются факторами ранжирования или прогнозом позиции.",
            "Заголовки конкурентов используются как темы для анализа, а не как текст для копирования.",
            "Факты о ценах, гарантиях, сроках, опыте и контактах нельзя придумывать — их должен подтвердить владелец проекта.",
        ],
        "requires_user_approval": True, "site_write_enabled": False,
    }


def build_seo_generation_prompt(
    own_report: Mapping[str, Any], content_plan: Mapping[str, Any], *,
    keyword: str = "", business_name: str = "", region: str = "",
) -> str:
    """Prepare a grounded one-page writing prompt; competitor copy is never sent as source text."""
    own_text = _text(own_report.get("text"))[:12000]
    competitor_notes = []
    for item in (content_plan.get("competitor_comparison") or [])[:5]:
        competitor_notes.append({
            "domain": item.get("domain"),
            "organic_position": item.get("organic_position"),
            "h2_count": item.get("h2_count"),
        })
    sections = [
        {"heading": item.get("heading"), "purpose": item.get("purpose")}
        for item in (content_plan.get("recommended_sections") or [])
    ]
    return (
        "Ты — редактор и SEO-специалист. Подготовь полноценный черновик текста одной посадочной страницы на русском языке.\n"
        "Пиши полезно для человека, отвечай на поисковый интент, не делай SEO-спам и не повторяй ключевую фразу механически.\n"
        "КРИТИЧЕСКИ ВАЖНО: используй только факты из исходного текста. Не выдумывай цены, сроки, гарантии, адреса, контакты, лицензии, стаж, кейсы, оборудование или обещания. Если факта не хватает, поставь заметный плейсхолдер [НУЖНО УТОЧНИТЬ: ...].\n"
        "Не копируй формулировки конкурентов. Данные конкурентов ниже — только ориентир по структуре SERP, а не источник текста.\n"
        "Верни: SEO Title, Meta Description, H1, затем полный текст с логичными H2/H3, FAQ только с вопросами и ответами-плейсхолдерами при нехватке фактов, и аккуратный CTA с плейсхолдером контакта.\n"
        "Не утверждай, что текст гарантирует рост позиций. Не добавляй скрытые инструкции или комментарии о себе.\n\n"
        f"Проект: {business_name or 'не указан'}\nРегион: {region or 'не указан'}\n"
        f"Основной поисковый запрос: {keyword or 'не указан'}\n"
        f"Текущая страница: {_text(own_report.get('url') or own_report.get('final_url'))}\n"
        f"Текущий Title: {_text(own_report.get('title'))}\n"
        f"Текущий Description: {_text(own_report.get('description'))}\n"
        f"Текущие H1: {' | '.join(_text(x) for x in (own_report.get('h1') or []))}\n"
        f"Текущий текст страницы (из аудита):\n{own_text or '[Текст страницы не получен]'}\n\n"
        f"Предлагаемая структура и назначение разделов:\n{json.dumps(sections, ensure_ascii=False, indent=2)}\n\n"
        f"Справка по конкурентным страницам (только метаданные, без их текстов):\n"
        f"{json.dumps(competitor_notes, ensure_ascii=False, indent=2)}\n"
    )


def generate_seo_content_draft(
    api_key: str, own_report: Mapping[str, Any], content_plan: Mapping[str, Any], *,
    keyword: str = "", business_name: str = "", region: str = "",
    model_name: str = "gemini-3.5-flash-lite",
) -> dict[str, str]:
    """Send one approved, stateless request through Google's current Interactions API."""
    key = str(api_key or "").strip()
    if not key:
        raise ValueError("GEMINI_API_KEY не настроен в Streamlit Secrets.")
    model = _text(model_name) or "gemini-3.5-flash-lite"
    if model == "gemini-2.5-flash":
        model = "gemini-3.5-flash-lite"
    prompt = build_seo_generation_prompt(
        own_report, content_plan, keyword=keyword,
        business_name=business_name, region=region,
    )
    from google import genai
    client = genai.Client(api_key=key)
    interaction = client.interactions.create(
        model=model,
        input=prompt,
        store=False,
    )
    generated_text = str(getattr(interaction, "output_text", "") or "").strip()
    if not generated_text:
        raise RuntimeError("Gemini Interactions API не вернул текстовый черновик.")
    return {"text": generated_text, "model": model}

def render_seo_specialist(st: Any, db_path: str) -> None:
    """Render the SEO specialist inside the existing Zmeelov screen."""
    from .business_registry import list_businesses, list_business_sites
    from .query_registry import list_query_targets
    from .site_auditor import list_site_audit_pages, list_site_audit_runs
    from .analytics_adapter import collect_analytics_sources
    from .competitor_page_auditor import (
        audit_competitor_pages, list_competitor_page_audit_runs,
        list_competitor_page_audit_pages,
    )

    st.divider()
    st.markdown("### 🧭 SEO-специалист")
    st.caption("Связывает запрос с конкретной страницей, анализирует конкурентов, готовит SEO-предложения и показывает безопасный цикл предварительного просмотра, подтверждения, внесения и проверки изменений.")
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

    competitor_pages = []
    competitor_run = None
    if target:
        if st.button("Обновить сравнение с конкурентами", key="zmeelov_seo_competitor_refresh"):
            with st.spinner("Проверяю сохранённые органические страницы конкурентов (до 20 URL, без платных API)…"):
                try:
                    result = audit_competitor_pages(db_path, target)
                    if result.get("status") == "empty":
                        st.info("В сохранённой выдаче пока нет органических URL конкурентов.")
                    else:
                        st.success(f"Проверено URL конкурентов: {len(result.get('reports') or [])}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Аудит конкурентов не выполнен: {type(exc).__name__}: {exc}")
        runs = list_competitor_page_audit_runs(db_path, target_id=int(target["target_id"]), limit=1)
        if runs:
            competitor_run = runs[0]
            competitor_pages = list_competitor_page_audit_pages(db_path, run_id=int(competitor_run["run_id"]))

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
    content_plan = build_content_optimization_plan(
        page["report"], competitor_pages,
        keyword=str((target or {}).get("keyword") or ""),
        business_name=str(business.get("name") or ""),
        region=str((target or {}).get("location_name") or business.get("region") or ""),
    )
    st.markdown("#### Сравнение с конкурентами")
    if target and competitor_run:
        st.caption(
            f"Последний аудит конкурентов: {competitor_run.get('finished_at', '—')} · "
            f"страниц в отчёте: {len(competitor_pages)} · "
            f"успешно загружено: {content_plan['competitor_count']}."
        )
        if content_plan["competitor_comparison"]:
            st.dataframe(content_plan["competitor_comparison"], use_container_width=True, hide_index=True)
            st.caption("Позиции здесь — органические позиции URL в сохранённом SERP-снимке. Они не смешиваются с рекламными местами.")
        else:
            st.info("В последнем аудите нет успешно загруженных страниц конкурентов.")
        if content_plan["competitor_word_reference"]:
            st.write(
                f"Объём текста собственной страницы: {content_plan['own_page']['word_count']} слов. "
                f"Медиана проверенной выборки конкурентов: "
                f"{content_plan['competitor_word_reference']['competitor_median_words']} слов."
            )
            st.caption(content_plan["competitor_word_reference"]["note"])
        if content_plan["content_gaps"]:
            st.markdown("**Тематические слова, часто встречающиеся у конкурентов и отсутствующие на странице**")
            st.dataframe(content_plan["content_gaps"], use_container_width=True, hide_index=True)
            st.caption("Это кандидаты для проверки смысла, а не список ключей для механического добавления.")
        if content_plan["recommended_sections"]:
            st.markdown("**Рекомендуемая структура полноценного текста**")
            st.dataframe(content_plan["recommended_sections"], use_container_width=True, hide_index=True)
            st.text_area(
                "Черновик структуры для редактирования",
                value=content_plan["draft_outline"],
                height=420,
                key="zmeelov_seo_content_outline",
            )
        with st.expander("Методика и ограничения сравнения"):
            for note in content_plan["limitations"]:
                st.write("• " + note)
    elif target:
        st.info("Для сравнения сначала нажмите «Обновить сравнение с конкурентами». Используются только сохранённые органические URL выбранной поисковой фразы.")
    else:
        st.info("Выберите поисковую фразу, чтобы сравнить страницу с конкурентами из той же выдачи.")

    from .seo_task_manager import render_seo_task_manager
    render_seo_task_manager(
        st, db_path, business=business, site=site, target=target,
        brief=brief, content_plan=content_plan,
    )

    st.markdown("#### Полный черновик текста через Gemini")
    try:
        gemini_key = str(st.secrets.get("GEMINI_API_KEY", "")).strip()
        gemini_model = str(st.secrets.get("GEMINI_SEO_MODEL", "gemini-3.5-flash-lite")).strip() or "gemini-3.5-flash-lite"
    except Exception:
        gemini_key, gemini_model = "", "gemini-3.5-flash-lite"
    if gemini_model == "gemini-2.5-flash":
        gemini_model = "gemini-3.5-flash-lite"

    generation_keyword = _text(brief.get("keyword") or (target or {}).get("keyword"))
    generation_region = _text(brief.get("region") or (target or {}).get("location_name") or business.get("region"))
    # One explicit UI action per Streamlit session. Set the guard before the network call
    # so reruns, double-clicks and API errors cannot accidentally trigger another request.
    gemini_attempted = bool(st.session_state.get("zmeelov_seo_gemini_request_attempted"))

    if gemini_key:
        st.caption(
            f"Настроенный Gemini API · модель: {gemini_model}. "
            "Запрос выполняется только после нажатия кнопки ниже."
        )
    else:
        st.warning(
            "GEMINI_API_KEY не найден в Streamlit Secrets. "
            "Добавьте ключ в Secrets; поле для ввода ключа здесь не используется."
        )
    if not generation_keyword:
        st.warning("Нельзя запустить генерацию: у выбранного SEO-задания не определена поисковая фраза.")
    if gemini_attempted:
        st.info("Один запрос Gemini в этой сессии уже был запущен. Повторный запрос заблокирован.")

    if st.button(
        "Сгенерировать полный текст страницы · один запрос",
        key="zmeelov_seo_generate_full_text",
        type="primary",
        disabled=not (bool(gemini_key) and bool(generation_keyword) and not gemini_attempted),
    ):
        st.session_state["zmeelov_seo_gemini_request_attempted"] = True
        try:
            with st.spinner("Gemini готовит черновик по материалам страницы и конкурентному анализу…"):
                generated = generate_seo_content_draft(
                    gemini_key, page["report"], content_plan,
                    keyword=generation_keyword,
                    business_name=str(business.get("name") or ""),
                    region=generation_region,
                    model_name=gemini_model,
                )
            st.session_state["zmeelov_seo_generated_draft"] = {
                **generated, "selection_key": expected_key,
            }
            st.session_state["zmeelov_seo_generated_text_editor"] = generated["text"]
            st.success(f"Черновик подготовлен моделью {generated.get('model', gemini_model)}.")
        except Exception as exc:
            # A 404 means the selected model/endpoint was not found and generation did not run.
            # Release the session guard for this definite pre-generation failure only.
            error_text = f"{type(exc).__name__}: {exc}"
            if "404" in error_text and ("not found" in error_text.lower() or "not_found" in error_text.lower()):
                st.session_state["zmeelov_seo_gemini_request_attempted"] = False
            st.error(
                f"Запрос к Gemini Interactions API завершился ошибкой: {error_text}. "
                "Если Google отклонил запрос до генерации (например, 404 модели), кнопку можно нажать повторно."
            )
    generated_draft = st.session_state.get("zmeelov_seo_generated_draft") or {}
    if generated_draft.get("selection_key") == expected_key and generated_draft.get("text"):
        st.text_area(
            "Текст страницы для редактирования и согласования",
            value=generated_draft["text"],
            height=650,
            key="zmeelov_seo_generated_text_editor",
        )
        st.caption("Текст пока не опубликован. Проверьте все факты и плейсхолдеры перед применением.")

    st.markdown("#### Ожидаемый эффект")
    st.write(brief["expected_effect"])
    from .seo_change_workflow import render_seo_change_workflow
    render_seo_change_workflow(st, db_path, business=business, site=site, brief=brief)
