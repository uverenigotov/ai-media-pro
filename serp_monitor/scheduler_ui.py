"""Zmeelov reports, editorial calendar and confirmed manual publishing UI."""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any


def load_scheduler_reports(db_path: str | Path, limit: int = 10) -> list[dict[str, Any]]:
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        return []
    try:
        with connect(db_path) as conn:
            rows = conn.execute("""
                SELECT report_id, run_id, report_type, created_at, report_json
                FROM zmeelov_serp_scheduler_reports
                ORDER BY created_at DESC LIMIT ?
            """, (max(1, min(int(limit), 50)),)).fetchall()
    except Exception:
        return []
    reports: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["report_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        reports.append({
            "report_id": str(row["report_id"]),
            "run_id": str(row["run_id"]),
            "report_type": str(row["report_type"]),
            "created_at": str(row["created_at"]),
            "payload": payload,
        })
    return reports


def render_monitoring_budget_plan(st: Any, db_path: str | Path) -> dict[str, Any] | None:
    """Display a dynamic forecast without changing the approved execution budget."""
    from .budget_planner import calculate_monitoring_plan
    from .business_registry import list_business_sites
    from .query_registry import list_query_targets
    from .site_management import list_site_query_assignments
    from .scheduler import scheduler_settings

    try:
        targets = list_query_targets(db_path, include_inactive=False)
        sites = list_business_sites(db_path, include_inactive=True)
        assignments = list_site_query_assignments(db_path)
        settings = scheduler_settings()
        plan = calculate_monitoring_plan(
            targets, sites, assignments,
            checks_per_day=settings["checks_per_day"],
            yandex_cost_per_1000_rub=settings["xmlstock_cost_per_1000_rub"],
            google_cost_per_1000_rub=settings["xmlstock_google_cost_per_1000_rub"],
            approved_daily_budget_rub=settings["xmlstock_daily_budget_rub"],
        )
    except Exception as exc:
        st.caption(f"Прогноз покрытия временно недоступен: {type(exc).__name__}.")
        return None

    st.markdown("#### План покрытия и прогноз расходов")
    columns = st.columns(4)
    columns[0].metric("Активных сайтов", plan["active_sites"])
    columns[1].metric("Целей в плане", plan["active_targets_in_plan"])
    columns[2].metric("Запросов в сутки", plan["daily_requests_full_coverage"])
    columns[3].metric("Полный прогноз в месяц", f"{plan['monthly_cost_rub']:.2f} ₽")
    st.caption(
        f"Полный охват: {plan['checks_per_day']} проверки в сутки для каждой цели · "
        f"Google: {plan['google_targets']} · Яндекс: {plan['yandex_targets']} · "
        f"Прогноз в день: {plan['daily_cost_rub']:.3f} ₽."
    )
    if plan["unassigned_active_targets"]:
        st.warning(
            f"Активных целей без привязки к активному сайту: {plan['unassigned_active_targets']}. "
            "Их нужно проверить в реестре до включения в полный охват."
        )
    if not plan["full_coverage_within_approved_budget"]:
        st.warning(
            f"Текущий разрешённый предел: {plan['approved_daily_budget_rub']:.3f} ₽/сутки. "
            f"Для полного охвата требуется примерно {plan['daily_cost_rub']:.3f} ₽/сутки; "
            f"разница — {plan['daily_budget_gap_rub']:.3f} ₽/сутки. "
            f"При текущем пределе расчётное покрытие — {plan['coverage_within_approved_budget_percent']:.1f}%."
        )
    st.caption(
        "Это прогноз, а не запуск запросов. Лимит расходов не увеличивается, расписание и настройки провайдера не меняются. "
        + plan["assumption"]
    )
    if plan["per_business"]:
        st.dataframe(
            [
                {
                    "Проект": row["business"],
                    "Активных целей": row["active_targets"],
                    "Google": row["google_targets"],
                    "Яндекс": row["yandex_targets"],
                    "Запросов/сутки": row["daily_requests"],
                    "Прогноз ₽/сутки": round(row["daily_cost_rub"], 3),
                }
                for row in plan["per_business"]
            ],
            use_container_width=True,
            hide_index=True,
        )
    return plan


def _streamlit_secret(st: Any, key: str) -> str:
    try:
        value = st.secrets.get(key)
    except Exception:
        value = None
    return str(value or os.environ.get(key) or "").strip()


def render_editorial_publishing(st: Any) -> None:
    """Editorial calendar with a reviewed custom-article and image publishing path."""
    from .seo_editorial import (
        ARTICLE_LIBRARY, NEWS_URL, DEFAULT_INTERVAL_DAYS,
        _latest_publication, _parse_feed, _seo_title, _seo_description,
    )

    st.markdown("#### Новости Армавиртелеремонта")
    st.caption(
        "Материалы публикуются только после ручного подтверждения. "
        "Плановый интервал для очереди — 14 дней; собственную статью можно выпустить вручную."
    )
    try:
        request = urllib.request.Request(
            NEWS_URL + "feed.json",
            headers={"User-Agent": "AI-MEDIA-PRO-Zmeelov-Editorial/2.0"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            feed_items = _parse_feed(response.read(1_000_000).decode("utf-8", errors="replace"))
    except Exception as exc:
        st.warning(
            "Не удалось прочитать публичную ленту новостей. "
            f"Календарь и публикация временно заблокированы ({type(exc).__name__})."
        )
        return

    last_date = _latest_publication(feed_items)
    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    next_due = last_date + timedelta(days=DEFAULT_INTERVAL_DAYS) if last_date else None
    metrics = st.columns(3)
    metrics[0].metric("Интервал", "14 дней")
    metrics[1].metric("Последняя публикация", last_date.strftime("%d.%m.%Y") if last_date else "Нет данных")
    metrics[2].metric("Следующая плановая дата", next_due.strftime("%d.%m.%Y") if next_due else "—")

    mode = st.radio(
        "Источник материала",
        ["Моя статья", "Очередь Змеелова"],
        horizontal=True,
        key="zmeelov_editorial_source",
    )
    article_payload = None
    image_assets: list[dict[str, Any]] = []
    image_url = ""
    valid_for_publish = True

    if mode == "Моя статья":
        st.markdown("**Новый материал**")
        title = st.text_input("Заголовок статьи", key="zmeelov_custom_title", max_chars=140)
        slug = st.text_input(
            "Адрес статьи (латиницей, через дефис)",
            key="zmeelov_custom_slug",
            placeholder="primer-poleznoy-stati",
            max_chars=90,
        )
        keyword = st.text_input("Основной поисковый запрос", key="zmeelov_custom_keyword")
        description = st.text_area(
            "SEO-описание (для поисковой выдачи и соцсетей)",
            key="zmeelov_custom_description",
            max_chars=300,
            height=90,
        )
        body = st.text_area(
            "Текст статьи",
            key="zmeelov_custom_body",
            height=280,
            placeholder="Первый абзац — краткое вступление.\n\nСледующий абзац — основная часть.\n\nРазделяй абзацы пустой строкой.",
        )
        note = st.text_input(
            "Примечание в конце статьи (необязательно)",
            key="zmeelov_custom_note",
        )
        uploads = st.file_uploader(
            "Обложка и изображения в статье (до 3 файлов, общий размер до 1 МБ)",
            type=["jpg", "jpeg", "png", "webp"],
            accept_multiple_files=True,
            key="zmeelov_custom_cover",
        )
        if len(uploads or []) > 3:
            st.error("Можно загрузить не более трёх изображений: обложку и два изображения в статье.")
            valid_for_publish = False
        total_size = 0
        for index, upload in enumerate((uploads or [])[:3], start=1):
            raw_image = upload.getvalue()
            total_size += len(raw_image)
            suffix = str(getattr(upload, "name", "")).rsplit(".", 1)[-1].lower()
            extension = "jpg" if suffix in {"jpg", "jpeg"} else suffix
            image_assets.append({"bytes": raw_image, "extension": extension})
            st.image(raw_image, caption="Обложка" if index == 1 else f"Изображение в статье {index - 1}", use_container_width=True)
        if total_size > 1_000_000:
            st.error("Общий размер изображений превышает 1 МБ. Уменьши файлы перед загрузкой.")
            valid_for_publish = False
            image_assets = []
        if image_assets and slug.strip():
            first = image_assets[0]
            image_url = NEWS_URL + "images/" + slug.strip().lower() + "." + first["extension"]
        paragraphs = [" ".join(part.split()) for part in body.split("\n\n") if part.strip()]
        article_payload = {
            "title": title.strip(),
            "slug": slug.strip().lower(),
            "keyword": keyword.strip(),
            "description": description.strip(),
            "body": body,
            "note": note.strip(),
            "image_alt": title.strip(),
            "image_caption": title.strip(),
        }
        st.markdown("**Предпросмотр перед публикацией**")
        if title.strip():
            st.markdown("# " + title.strip())
            st.caption("SEO-заголовок: " + _seo_title({"title": title.strip()}))
        if description.strip():
            st.caption("SEO-описание: " + _seo_description({"description": description.strip()}))
        if slug.strip():
            st.caption("SEO-адрес: " + NEWS_URL + slug.strip().lower() + ".html")
        if paragraphs:
            st.markdown(paragraphs[0])
            for paragraph in paragraphs[1:]:
                st.write(paragraph)
        if not title.strip() or not slug.strip() or len(paragraphs) < 2 or len(description.strip()) < 40:
            st.info("Для публикации заполни заголовок, URL, SEO-описание (от 40 символов) и минимум два абзаца.")
            valid_for_publish = False
        if slug.strip() and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug.strip().lower()):
            st.warning("В URL допустимы только латинские буквы, цифры и дефисы.")
            valid_for_publish = False
    else:
        published_slugs = {
            str(item.get("url") or "").rsplit("/", 1)[-1].removesuffix(".html")
            for item in feed_items
        }
        article = next((item for item in ARTICLE_LIBRARY if item["slug"] not in published_slugs), None)
        if article is None:
            st.info("Подготовленная очередь исчерпана. Выбери «Моя статья», чтобы добавить собственный материал.")
            valid_for_publish = False
        else:
            article_payload = None
            st.markdown("**Следующий материал в очереди**")
            st.write(article["title"])
            st.caption(f"Тема: {article['keyword']} · {article['excerpt']}")
            with st.expander("Предпросмотр материала перед публикацией", expanded=True):
                st.markdown(article["lead"])
                for heading, paragraphs in article["sections"]:
                    st.markdown(f"**{heading}**")
                    for paragraph in paragraphs:
                        st.write(paragraph)
                st.info(article["note"])

    publish_url = _streamlit_secret(st, "ZMELOV_MANUAL_PUBLISH_URL")
    publish_key = _streamlit_secret(st, "ZMELOV_MANUAL_PUBLISH_KEY")
    invoke_key = _streamlit_secret(st, "ZMELOV_YC_INVOKE_API_KEY")
    if not publish_url or not publish_key or not invoke_key:
        st.info(
            "Ручной вызов не подключён. В Streamlit Secrets нужны "
            "ZMELOV_MANUAL_PUBLISH_URL, ZMELOV_MANUAL_PUBLISH_KEY и "
            "ZMELOV_YC_INVOKE_API_KEY. GitHub-токен остаётся только в Yandex Cloud Function."
        )
        return

    confirmed = st.checkbox(
        "Я проверил текст, обложку и SEO-данные и подтверждаю публикацию на сайте.",
        key="zmeelov_manual_news_confirm",
    )
    if st.button(
        "Опубликовать материал сейчас",
        type="primary",
        disabled=not (confirmed and valid_for_publish),
        key="zmeelov_manual_news_publish",
    ):
        expected_slug = (
            article_payload["slug"] if article_payload
            else article["slug"]
        )
        payload_data = {
            "action": "news_publish_now",
            "manual_key": publish_key,
            "expected_slug": expected_slug,
            "article": article_payload,
            "images_base64": [
                {"content": base64.b64encode(item["bytes"]).decode("ascii"), "extension": item["extension"]}
                for item in image_assets
            ],
        }
        payload = json.dumps(payload_data, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            publish_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Api-Key " + invoke_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.loads(response.read(1_000_000).decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            try:
                result = json.loads(exc.read(1_000_000).decode("utf-8", errors="replace"))
            except Exception:
                result = {"status": "error", "reason": f"http_{exc.code}"}
        except Exception as exc:
            result = {"status": "error", "reason": type(exc).__name__}

        if isinstance(result, dict) and isinstance(result.get("body"), str):
            try:
                result = json.loads(result["body"])
            except (TypeError, ValueError):
                pass
        status = str(result.get("status") or "error") if isinstance(result, dict) else "error"
        if status == "published":
            st.success("Материал опубликован. Проверки текста, изображения и ленты пройдены.")
            if result.get("article_url"):
                st.markdown(f"[Открыть публикацию]({result['article_url']})")
            for index, image_link in enumerate(result.get("image_urls") or ([result["image_url"]] if result.get("image_url") else []), start=1):
                st.markdown(f"[Открыть изображение {index}]({image_link})")
            st.caption(f"Следующая плановая дата: {result.get('next_due_date', '—')}.")
        elif status == "verification_pending":
            st.warning("Коммит создан, но не все проверки сайта завершены. Не запускай публикацию повторно.")
            st.write({
                "Текст": result.get("text_verified"),
                "Изображение": result.get("image_verified"),
                "Лента": result.get("feed_verified"),
            })
            if result.get("article_url"):
                st.markdown(f"[Проверить публикацию]({result['article_url']})")
        elif status == "preview_changed":
            st.warning("Очередь изменилась после предпросмотра. Обнови страницу и проверь материал заново.")
        elif status == "duplicate":
            st.warning("Материал с таким URL уже есть в ленте. Повторная публикация остановлена.")
        elif status == "invalid_image":
            st.error("Изображение не прошло проверку: " + str(result.get("reason")))
        else:
            st.error(
                "Публикация не подтверждена: "
                + str(result.get("reason") or result.get("status") or "неизвестная ошибка")
            )

def render_scheduler_reports(st: Any, db_path: str | Path, limit: int = 10) -> None:
    render_monitoring_budget_plan(st, db_path)
    render_editorial_publishing(st)
    st.markdown("#### Автоматические отчёты SERP")
    reports = load_scheduler_reports(db_path, limit=limit)
    if not reports:
        st.caption("Отчёты появятся здесь после первого автоматического цикла Змеелова.")
        return

    for index, item in enumerate(reports):
        payload = item["payload"]
        status = str(payload.get("status") or "unknown")
        total = int(payload.get("requests_total") or 0)
        xmlstock_count = int(payload.get("xmlstock_requests") or 0)
        cost = float(payload.get("estimated_xmlstock_cost_rub") or 0)
        report_type = item["report_type"]
        google_counts = payload.get("google_provider_requests") or {}
        google_label = ", ".join(f"{provider}: {count}" for provider, count in sorted(google_counts.items()))
        label = (
            f"{item['created_at']} · {report_type} · {status} · запросов: {total} · "
            f"XMLstock: {xmlstock_count} · Google: {google_label or '—'} · оценка: {cost:.3f} ₽"
        )
        with st.expander(label, expanded=index == 0):
            if report_type in {"daily", "weekly"}:
                st.write(
                    f"Период: {payload.get('period_start')} — {payload.get('period_end')}. "
                    f"Циклов: {payload.get('runs_count', 0)}; изменений: {payload.get('changes_count', 0)}."
                )
                st.write("Google-запросы по провайдерам:", payload.get("google_provider_requests", {}))
                st.write("Статусы циклов:", payload.get("run_statuses", {}))
                for event in payload.get("notifications") or []:
                    st.markdown(f"• {event.get('message', '')}")
                    st.caption(f"{event.get('severity', '')} · доставка: {event.get('delivery_status', '')}")
                continue

            results = payload.get("results") or []
            if not results:
                st.caption("В этом цикле не было выполненных проверок.")
            for result in results:
                keyword = str(result.get("keyword") or "Без названия")
                engine = str(result.get("search_engine") or "").upper()
                region = str(result.get("region") or "")
                result_status = str(result.get("status") or "")
                st.markdown(f"**{engine}: {keyword}** — {region} — {result_status}")
                if result.get("reason"):
                    st.caption(f"Причина остановки: {result['reason']}")
                if result.get("error"):
                    st.warning(str(result["error"]))
                owned = result.get("owned_sites") or []
                if owned:
                    st.write("Позиции собственных сайтов:")
                    st.dataframe(owned, use_container_width=True, hide_index=True)
                competitors = result.get("top_competitors") or []
                if competitors:
                    st.write("Топ-5 органических конкурентов:")
                    st.dataframe(competitors, use_container_width=True, hide_index=True)


def load_scheduler_notifications(db_path: str | Path, limit: int = 30) -> list[dict[str, Any]]:
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        return []
    try:
        with connect(db_path) as conn:
            rows = conn.execute("""
                SELECT created_at, event_type, severity, message,
                       delivery_status, delivery_error, payload_json
                FROM zmeelov_serp_notifications
                ORDER BY created_at DESC LIMIT ?
            """, (max(1, min(int(limit), 100)),)).fetchall()
    except Exception:
        return []
    result = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        result.append({**dict(row), "payload": payload})
    return result


def render_scheduler_notifications(st: Any, db_path: str | Path, limit: int = 30) -> None:
    st.markdown("#### Изменения позиций и конкурентов")
    notifications = load_scheduler_notifications(db_path, limit=limit)
    if not notifications:
        st.caption("Уведомления появятся после сравнения двух автоматических снимков.")
        return
    for item in notifications:
        payload = item.get("payload") or {}
        engine = str(payload.get("search_engine") or "").upper()
        keyword = str(payload.get("keyword") or "")
        region = str(payload.get("region") or "")
        context = " · ".join(value for value in (engine, keyword, region) if value)
        st.markdown(f"**{item.get('message', '')}**")
        st.caption(
            f"{item.get('created_at')} · {context} · "
            f"{item.get('severity')} · доставка: {item.get('delivery_status')}"
        )
        if item.get("delivery_error"):
            st.caption(f"Ошибка Telegram: {item['delivery_error']}")
