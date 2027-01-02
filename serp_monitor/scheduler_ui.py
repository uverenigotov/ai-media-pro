"""Zmeelov scheduler reports and monitoring notifications UI."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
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



def _news_editor_secret(st: Any, key: str) -> str:
    try:
        value = st.secrets.get(key)
    except Exception:
        value = None
    return str(value or os.environ.get(key) or "").strip()


def _normalize_news_key(value: Any) -> str:
    """Normalize secrets whether entered raw or with an optional Api-Key prefix."""
    supplied = str(value or "").strip()
    parts = supplied.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "api-key":
        return parts[1].strip()
    return supplied


def _news_editor_request(url: str, invoke_key: str, manual_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Send every editor action through one canonical JSON and authorization contract."""
    endpoint = str(url or "").strip()
    invoke_secret = _normalize_news_key(invoke_key)
    manual_secret = _normalize_news_key(manual_key)
    if not endpoint or not invoke_secret or not manual_secret:
        return {"status": "error", "reason": "missing_endpoint_or_authorization_key"}
    if not isinstance(payload, dict):
        return {"status": "error", "reason": "invalid_payload"}
    try:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return {"status": "error", "reason": "invalid_payload"}
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": "Api-Key " + invoke_secret,
            "X-Zmeelov-Manual-Key": manual_secret,
            "Accept": "application/json",
        },
        method="POST",
    )

    def parse_response(raw: bytes) -> dict[str, Any]:
        try:
            value = json.loads(raw.decode("utf-8", errors="replace"))
        except (TypeError, ValueError):
            return {"status": "error", "reason": "non_json_response",
                    "response_excerpt": raw[:500].decode("utf-8", errors="replace")}
        if isinstance(value, dict) and isinstance(value.get("body"), str):
            try:
                nested = json.loads(value["body"])
                if isinstance(nested, dict):
                    value = {**value, **nested}
            except (TypeError, ValueError):
                pass
        elif isinstance(value, dict) and isinstance(value.get("body"), dict):
            value = {**value, **value["body"]}
        return value if isinstance(value, dict) else {
            "status": "error", "reason": "invalid_response_shape"
        }

    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            result = parse_response(response.read(2_000_000))
            result.setdefault("http_status", int(getattr(response, "status", 200)))
            return result
    except urllib.error.HTTPError as exc:
        try:
            result = parse_response(exc.read(1_000_000))
        except Exception:
            result = {"status": "error", "reason": "unreadable_http_error"}
        result.setdefault("http_status", int(exc.code))
        result.setdefault("gateway_reason", str(exc.reason))
        return result
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return {
            "status": "error",
            "reason": "network_error",
            "details": str(reason)[:300],
        }


def _parse_article_text(text: str) -> dict[str, Any]:
    """Parse a labelled plain-text Gemini article draft."""
    source = str(text or "").strip()
    if source.startswith("```"):
        source = re.sub(r"^```[^\n]*\n?", "", source)
        source = re.sub(r"\n?```\s*$", "", source).strip()
    aliases = {
        "ЗАГОЛОВОК": "title", "TITLE": "title", "SEO TITLE": "title",
        "SEO DESCRIPTION": "description", "SEO-ОПИСАНИЕ": "description",
        "КЛЮЧЕВАЯ ФРАЗА": "keyword", "KEYWORD": "keyword",
        "SLUG": "slug", "ВСТУПЛЕНИЕ": "lead", "LEAD": "lead",
        "ПРИМЕЧАНИЕ ПО БЕЗОПАСНОСТИ": "note", "ПРИМЕЧАНИЕ": "note", "NOTE": "note",
    }
    fields: dict[str, list[str]] = {}
    sections: list[dict[str, Any]] = []
    current_field = None
    current_section = None
    for line in source.splitlines():
        value = line.strip()
        if not value:
            if current_field:
                fields.setdefault(current_field, []).append("")
            elif current_section is not None:
                current_section["_lines"].append("")
            continue
        match = re.match(r"^(?:РАЗДЕЛ|SECTION)\s*\d*\s*[:：—-]\s*(.+)$", value, re.I)
        if match:
            current_field = None
            current_section = {"heading": match.group(1).strip(), "_lines": []}
            sections.append(current_section)
            continue
        match = re.match(r"^([A-ZА-ЯЁ][A-ZА-ЯЁ0-9 _-]{1,45})\s*[:：]\s*(.*)$", value, re.I)
        if match and match.group(1).strip().upper() in aliases:
            current_field = aliases[match.group(1).strip().upper()]
            current_section = None
            if match.group(2).strip():
                fields.setdefault(current_field, []).append(match.group(2).strip())
            continue
        if current_field:
            fields.setdefault(current_field, []).append(value)
        elif current_section is not None:
            current_section["_lines"].append(value)
    parsed = {key: "\n".join(lines).strip() for key, lines in fields.items()}
    parsed["sections"] = []
    for section in sections:
        paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", "\n".join(section["_lines"])) if p.strip()]
        if section["heading"] and paragraphs:
            parsed["sections"].append({"heading": section["heading"], "paragraphs": paragraphs})
    missing = [key for key in ("title", "description", "slug", "lead") if not parsed.get(key)]
    if missing or not parsed["sections"]:
        absent = ", ".join(missing) if missing else "разделы статьи"
        raise ValueError("В ответе модели не найдены: " + absent + ". Проверьте маркеры в тексте.")
    parsed.setdefault("keyword", parsed["title"])
    parsed.setdefault("note", "Внутри телевизора могут сохраняться опасные напряжения. Не вскрывайте корпус самостоятельно.")
    parsed["slug"] = parsed["slug"].strip().lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", parsed["slug"]):
        raise ValueError("Исправьте SLUG: только латиница, цифры и дефисы.")
    return parsed


def _prepare_news_image_upload(uploaded: Any) -> tuple[str, bytes, int]:
    """Optimize uploads while keeping JPG/PNG formats accepted by the deployed worker."""
    import io
    from PIL import Image, ImageOps

    original = uploaded.getvalue()
    if not original or len(original) > 5 * 1024 * 1024:
        raise ValueError("Исходный файл должен быть не больше 5 МБ.")
    source_name = str(getattr(uploaded, "name", "image")).strip()
    source_ext = source_name.rsplit(".", 1)[-1].lower() if "." in source_name else ""
    if source_ext not in {"jpg", "jpeg", "png", "webp"}:
        raise ValueError("Поддерживаются только JPG, PNG и WebP.")
    try:
        with Image.open(io.BytesIO(original)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
    except Exception as exc:
        raise ValueError("Не удалось открыть изображение. Проверьте файл.") from exc

    # The currently deployed worker accepts JPG and PNG. Keep transparency for PNG
    # artwork; convert WebP inputs to PNG/JPG so no worker deployment is required.
    keep_png = source_ext == "png" or ("A" in image.getbands() or "transparency" in image.info)
    output_format = "PNG" if keep_png else "JPEG"
    output_ext = ".png" if keep_png else ".jpg"
    image = image.convert("RGBA" if keep_png else "RGB")

    def encode(source: Any) -> bytes:
        output = io.BytesIO()
        if output_format == "PNG":
            # Palette PNG is much smaller for illustrations and preserves transparency.
            try:
                quantized = source.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
                quantized.save(output, format="PNG", optimize=True, compress_level=9)
            except Exception:
                output = io.BytesIO()
                source.save(output, format="PNG", optimize=True, compress_level=9)
        else:
            source.save(output, format="JPEG", quality=88, optimize=True, progressive=True)
        return output.getvalue()

    data = b""
    for size in ((2200, 2200), (1800, 1800), (1500, 1500), (1200, 1200), (900, 900)):
        image.thumbnail(size, Image.Resampling.LANCZOS)
        data = encode(image)
        if data and len(data) <= 1_600_000:
            break
    if not data or len(data) > 1_600_000:
        raise ValueError("Не удалось подготовить изображение до 1,6 МБ. Попробуйте исходник меньшего разрешения.")
    return source_name.rsplit(".", 1)[0] + output_ext, data, len(original)


def render_news_management(st: Any) -> None:
    """Manual editor for existing published news; intentionally has no publishing queue."""
    st.markdown("#### Ручное управление существующими новостями")
    st.caption(
        "Здесь можно открыть, изменить или удалить уже опубликованную новость. "
        "Новые статьи, автопубликация, очередь и расписание публикаций не используются."
    )
    endpoint = _news_editor_secret(st, "ZMELOV_MANUAL_PUBLISH_URL")
    invoke_key = _news_editor_secret(st, "ZMELOV_YC_INVOKE_API_KEY")
    manual_key = _news_editor_secret(st, "ZMELOV_MANUAL_PUBLISH_KEY")
    # New article workflow: the user explicitly chooses the AI provider; publication remains manual.
    st.markdown("#### Создать новую полезную статью")
    st.caption(
        "Выберите автора — ChatGPT или Gemini. Черновик останется в редакторе; "
        "публикация выполняется только после отдельной ручной проверки и подтверждения."
    )
    topic = st.text_input(
        "Тема новой статьи",
        placeholder="Например: почему телевизор сам выключается и что безопасно проверить",
        key="zmeelov_news_generation_topic",
    )
    audience = st.text_input(
        "Что важно раскрыть в статье (необязательно)",
        placeholder="Например: простые проверки без вскрытия корпуса, когда нужна диагностика",
        key="zmeelov_news_generation_focus",
    )
    provider = st.radio(
        "Кто напишет статью?",
        ["Gemini (Google)", "ChatGPT (OpenAI)"],
        index=0,
        horizontal=True,
        key="zmeelov_news_generation_provider",
    )
    openai_key = _news_editor_secret(st, "OPENAI_API_KEY") if provider == "ChatGPT (OpenAI)" else ""
    gemini_key = _news_editor_secret(st, "GEMINI_API_KEY") if provider == "Gemini (Google)" else ""
    selected_api_key = openai_key or gemini_key
    provider_label = "ChatGPT" if provider == "ChatGPT (OpenAI)" else "Gemini"
    approve_generation = st.checkbox(
        f"Разрешаю отправить тему в {provider_label} API для генерации черновика (может расходоваться оплачиваемая квота API)",
        value=False,
        key="zmeelov_news_approve_generation",
    )
    if st.button(
        "✨ Сгенерировать полезную статью",
        type="primary",
        disabled=not (topic.strip() and selected_api_key and approve_generation),
        key="zmeelov_news_generate_article",
    ):
        prompt = f"""Ты — опытный технический редактор и SEO-копирайтер сайта «Армавиртелеремонт».
Подготовь полезную, точную и самостоятельную статью на русском языке для владельцев телевизоров.
Тема: {topic.strip()}
Дополнительный фокус: {audience.strip() or "раскрой тему с практической стороны"}.

Правила:
- Не выдумывай цены, адреса, телефоны, гарантии, истории клиентов и характеристики конкретных моделей.
- Не советуй вскрывать телевизор, работать с высоким напряжением или самостоятельно ремонтировать внутренние узлы.
- Разделяй безопасные внешние проверки и ситуации, когда нужна диагностика специалиста.
- Не повторяй ключевую фразу искусственно. Текст должен быть полезным, конкретным и естественным.
- Создай 5–7 содержательных разделов, в каждом 1–3 развёрнутых абзаца.
- SEO description 120–250 символов. Заголовок естественный, без кликбейта.
- slug только латиницей, цифрами и дефисами, без домена и расширения.
- Не используй JSON. Верни обычный текст строго с маркерами ниже, без вступительных пояснений:
ЗАГОЛОВОК: Заголовок статьи
SEO DESCRIPTION: SEO-описание
КЛЮЧЕВАЯ ФРАЗА: основная поисковая фраза
SLUG: latin-kebab-case
ВСТУПЛЕНИЕ:
Вступление из 2–4 предложений.

РАЗДЕЛ 1: Название раздела
Первый абзац.

Второй абзац.

РАЗДЕЛ 2: Название раздела
Текст раздела.

Повтори блоки РАЗДЕЛ N для всех 5–7 разделов.
ПРИМЕЧАНИЕ ПО БЕЗОПАСНОСТИ: Важное предупреждение по безопасности"""
        try:
            raw = ""
            model_name = ""
            with st.spinner(f"{provider_label} готовит черновик статьи…"):
                if provider == "ChatGPT (OpenAI)":
                    from openai import OpenAI

                    model_name = _news_editor_secret(st, "OPENAI_MODEL") or "gpt-4.1-mini"
                    client = OpenAI(api_key=openai_key)
                    response = client.chat.completions.create(
                        model=model_name,
                        messages=[
                            {"role": "system", "content": "Ты пишешь точные, полезные и безопасные технические статьи. Строго соблюдай формат обычного текста с маркерами из задания."},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.65,
                    )
                    raw = str(response.choices[0].message.content or "").strip()
                else:
                    import google.generativeai as genai

                    genai.configure(api_key=gemini_key)
                    available_models = []
                    try:
                        for model_info in genai.list_models():
                            if "generateContent" in getattr(model_info, "supported_generation_methods", []):
                                available_models.append(str(model_info.name).replace("models/", ""))
                    except Exception:
                        pass
                    priority = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash-latest", "gemini-1.5-flash", "gemini-1.5-pro", "gemini-pro"]
                    candidates = list(dict.fromkeys([m for m in priority if m in available_models] + available_models + priority))
                    last_error = None
                    response = None
                    for candidate in candidates:
                        try:
                            response = genai.GenerativeModel(candidate).generate_content(
                                prompt, generation_config={"temperature": 0.65}
                            )
                            if response and getattr(response, "text", ""):
                                model_name = candidate
                                raw = str(response.text or "").strip()
                                break
                        except Exception as model_error:
                            last_error = model_error
                            response = None
                    if not raw:
                        raise RuntimeError("Gemini не вернул текст статьи: " + type(last_error).__name__)
            if not raw:
                raise RuntimeError(provider_label + " вернул пустой ответ.")
            _parse_article_text(raw)
            st.session_state["zmeelov_news_generation_model"] = model_name
            st.session_state["zmeelov_news_draft_text"] = raw
            st.session_state["zmeelov_news_uploaded_images"] = []
            st.success(f"Черновик создан через {provider_label} ({model_name}). Проверьте и отредактируйте обычный текст ниже.")
        except Exception as exc:
            st.error("Не удалось сгенерировать статью: " + type(exc).__name__ + ": " + str(exc)[:500])
    if provider == "ChatGPT (OpenAI)" and not openai_key:
        st.info("Для ChatGPT добавьте OPENAI_API_KEY в Streamlit Secrets. Ключ не выводится и не сохраняется в GitHub. По желанию можно указать OPENAI_MODEL; по умолчанию используется gpt-4.1-mini.")
    elif provider == "Gemini (Google)" and not gemini_key:
        st.info("Для Gemini нужен уже используемый в AI MEDIA PRO секрет GEMINI_API_KEY. Значение ключа не выводится и не сохраняется в GitHub.")
    if "zmeelov_news_draft_text" in st.session_state:
        draft_text = st.text_area(
            "Черновик статьи (обычный текст — можно редактировать)",
            key="zmeelov_news_draft_text",
            height=520,
        )
        try:
            draft = _parse_article_text(draft_text)
            draft_slug = str(draft.get("slug") or "").strip()
        except (TypeError, ValueError) as exc:
            draft = None
            st.warning(str(exc) + " Исправьте текст и маркеры перед загрузкой изображений или публикацией.")
        # Uploaded image URLs belong to one draft slug only. Prevent an image from
        # a previous article being silently attached to a different article.
        if draft_slug:
            previous_slug = str(st.session_state.get("zmeelov_news_uploaded_images_slug") or "")
            if previous_slug != draft_slug:
                st.session_state["zmeelov_news_uploaded_images"] = []
                st.session_state["zmeelov_news_uploaded_images_slug"] = draft_slug

        uploaded_files = st.file_uploader(
            "Изображения статьи (JPG, PNG или WebP; до 5 МБ каждое)",
            type=["jpg", "jpeg", "png", "webp"],
            accept_multiple_files=True,
            key="zmeelov_news_image_uploads",
        )
        if uploaded_files and draft and st.button(
            "Загрузить изображения в медиатеку сайта",
            disabled=not (endpoint and invoke_key and manual_key and draft_slug),
            key="zmeelov_news_upload_images",
        ):
            import base64

            uploaded_urls = list(st.session_state.get("zmeelov_news_uploaded_images") or [])
            for uploaded in uploaded_files:
                try:
                    upload_name, optimized_data, original_size = _prepare_news_image_upload(uploaded)
                except (ValueError, OSError) as exc:
                    st.error(f"{uploaded.name}: ошибка подготовки изображения: {exc}")
                    continue

                optimized_size = len(optimized_data)
                output_format = "PNG" if upload_name.lower().endswith(".png") else "JPEG"
                st.caption(
                    f"{uploaded.name}: подготовлено как {output_format} "
                    f"({original_size / 1024:.0f} КБ → {optimized_size / 1024:.0f} КБ)."
                )
                try:
                    result = _news_editor_request(endpoint, invoke_key, manual_key, {
                        "action": "news_upload_image",
                        "slug": draft_slug,
                        "filename": upload_name,
                        "data_base64": base64.b64encode(optimized_data).decode("ascii"),
                    })
                except Exception as exc:
                    st.error(f"{uploaded.name}: ошибка обращения к серверу: {type(exc).__name__}: {exc}")
                    continue

                status = str(result.get("status") or "").strip().lower()
                image_url = str(result.get("url") or "").strip()
                if status in {"uploaded", "verification_pending"} and image_url.startswith(
                    "https://armavirteleremont.github.io/remontledtv/news/images/"
                ):
                    if image_url not in uploaded_urls:
                        uploaded_urls.append(image_url)
                    # Persist after every successful server response, not after the
                    # entire multi-file loop: a later failure must not lose prior URLs.
                    st.session_state["zmeelov_news_uploaded_images"] = uploaded_urls
                    st.session_state["zmeelov_news_uploaded_images_slug"] = draft_slug
                    if status == "verification_pending":
                        st.warning(
                            f"{uploaded.name}: сервер записал файл, но публичная проверка ещё не завершилась. "
                            "URL сохранён; повторно загружать этот файл не нужно."
                        )
                    else:
                        st.success(f"{uploaded.name}: файл загружен и проверен.")
                else:
                    details = result.get("reason") or result.get("details") or result.get("gateway_reason") or status or "нет статуса"
                    http_status = result.get("http_status")
                    suffix = f" (HTTP {http_status})" if http_status else ""
                    st.error(f"Не удалось загрузить {uploaded.name}{suffix}: {details}")

        image_urls = list(st.session_state.get("zmeelov_news_uploaded_images") or [])
        if image_urls:
            st.write("Изображения, привязанные к текущему URL статьи:")
            for image_url in image_urls:
                st.code(image_url)
        if draft:
            confirm_create = st.checkbox(
                "Проверил текст и подтверждаю создание и немедленную ручную публикацию этой статьи на сайте",
                key="zmeelov_news_confirm_create",
            )
            if st.button(
                "Опубликовать новую статью вручную",
                type="primary",
                disabled=not (confirm_create and endpoint and invoke_key and manual_key),
                key="zmeelov_news_create",
            ):
                # Add the agreed permanent topic tags to every new article.
                hashtags = (
                    "#Армавиртелеремонт #РемонтТелевизоров "
                    "#ПодсветкаТелевизора #НеисправностиТелевизоров "
                    "#РемонтТВАрмавир"
                )
                sections = list(draft.get("sections") or [])
                if not any(
                    hashtags in " ".join(str(p) for p in (section.get("paragraphs") or []))
                    for section in sections
                ):
                    sections.append({
                        "heading": "Тематические метки",
                        "paragraphs": [hashtags],
                    })
                draft["sections"] = sections
                body = "\n\n".join(
                    [str(draft.get("lead") or "")] +
                    [str(paragraph) for section in sections
                     for paragraph in (section.get("paragraphs") or [])]
                )
                article_payload = {
                    **draft,
                    "body": body,
                    "lead": draft.get("lead") or "",
                }
                result = _news_editor_request(endpoint, invoke_key, manual_key, {
                    "action": "news_create",
                    "article": article_payload,
                    "image_url": image_urls[0] if image_urls else "",
                    "inline_image_urls": image_urls[1:],
                })
                if result.get("status") == "created":
                    st.success("Новая статья опубликована и проверена: " + str(result.get("url") or ""))
                    for state_key in ("zmeelov_news_draft_json", "zmeelov_news_uploaded_images",
                                      "zmeelov_news_confirm_create", "zmeelov_news_items"):
                        st.session_state.pop(state_key, None)
                    st.rerun()
                elif result.get("status") == "verification_pending":
                    st.warning("Коммит создан, но проверка сайта не завершена. Не нажимайте публикацию повторно; проверьте GitHub и сайт.")
                elif result.get("status") == "conflict":
                    st.error("Лента сайта изменилась во время публикации. Обновите список и повторите проверку.")
                else:
                    st.error("Публикация не подтверждена: " + str(result.get("reason") or result.get("status")))

    st.markdown("---")
    if not endpoint or not invoke_key or not manual_key:
        st.warning(
            "Не настроен защищённый вызов редактора. Проверьте ZMELOV_MANUAL_PUBLISH_URL, "
            "ZMELOV_YC_INVOKE_API_KEY и ZMELOV_MANUAL_PUBLISH_KEY в Streamlit Secrets."
        )
        return

    if st.button("Обновить список новостей", key="zmeelov_news_refresh"):
        for state_key in (
            "zmeelov_news_items", "zmeelov_news_current", "zmeelov_news_editor_slug",
            "zmeelov_news_selected_url", "zmeelov_news_edit_title",
            "zmeelov_news_edit_seo_title", "zmeelov_news_edit_excerpt",
            "zmeelov_news_edit_html", "zmeelov_news_confirm_save",
            "zmeelov_news_confirm_delete",
        ):
            st.session_state.pop(state_key, None)
    if "zmeelov_news_items" not in st.session_state or st.session_state.get("zmeelov_news_refresh_requested"):
        result = _news_editor_request(endpoint, invoke_key, manual_key, {"action": "news_list"})
        if result.get("status") != "ok":
            st.error("Не удалось получить список новостей: " + str(result.get("reason") or result.get("status")))
            return
        st.session_state["zmeelov_news_items"] = result.get("items") or []
        st.session_state["zmeelov_news_refresh_requested"] = False

    items = st.session_state.get("zmeelov_news_items") or []
    if not items:
        st.info("В ленте сайта пока нет новостей.")
        return
    labels = {
        str(item.get("url") or ""): (
            str(item.get("date") or "") + " · " + str(item.get("title") or item.get("url") or "Без заголовка")
        )
        for item in items
    }
    selected_url = st.selectbox(
        "Выберите опубликованную новость",
        list(labels),
        format_func=lambda value: labels.get(value, value),
        key="zmeelov_news_selected_url",
    )
    slug = str(selected_url).removesuffix(".html")
    if st.button("Открыть новость для редактирования", key="zmeelov_news_open"):
        result = _news_editor_request(endpoint, invoke_key, manual_key, {"action": "news_read", "slug": slug})
        if result.get("status") != "ok":
            st.error("Не удалось открыть новость: " + str(result.get("reason") or result.get("status")))
        else:
            for state_key in (
                "zmeelov_news_edit_title", "zmeelov_news_edit_seo_title",
                "zmeelov_news_edit_excerpt", "zmeelov_news_edit_html",
                "zmeelov_news_confirm_save", "zmeelov_news_confirm_delete",
            ):
                st.session_state.pop(state_key, None)
            st.session_state["zmeelov_news_current"] = result
            st.session_state["zmeelov_news_editor_slug"] = slug

    current = st.session_state.get("zmeelov_news_current")
    if not current or st.session_state.get("zmeelov_news_editor_slug") != slug:
        return
    item = current.get("item") or {}
    st.markdown("---")
    st.markdown("**Редактирование выбранной новости**")
    title = st.text_input("Заголовок в ленте", value=str(item.get("title") or ""), key="zmeelov_news_edit_title")
    seo_title = st.text_input("SEO Title (должен совпадать с <title> в HTML)", value=str(item.get("seo_title") or ""), key="zmeelov_news_edit_seo_title")
    excerpt = st.text_area("Краткое описание в ленте и RSS", value=str(item.get("excerpt") or ""), key="zmeelov_news_edit_excerpt", height=90)
    source_html = st.text_area("HTML статьи", value=str(current.get("html") or ""), height=420, key="zmeelov_news_edit_html")
    with st.expander("Предпросмотр HTML"):
        st.components.v1.html(source_html, height=650, scrolling=True)

    confirm_save = st.checkbox(
        "Проверил изменения и подтверждаю сохранение на сайте",
        key="zmeelov_news_confirm_save",
    )
    if st.button("Сохранить изменения", type="primary", disabled=not confirm_save, key="zmeelov_news_save"):
        result = _news_editor_request(endpoint, invoke_key, manual_key, {
            "action": "news_save", "slug": slug, "html": source_html,
            "title": title, "seo_title": seo_title, "excerpt": excerpt,
        })
        if result.get("status") == "saved":
            st.success("Изменения записаны в GitHub и повторно прочитаны для проверки.")
            st.session_state.pop("zmeelov_news_current", None)
            st.session_state.pop("zmeelov_news_items", None)
            st.rerun()
        elif result.get("status") == "verification_pending":
            st.warning("Коммит создан, но повторная проверка не завершилась. Не повторяйте сохранение; проверьте сайт и GitHub.")
        elif result.get("status") == "conflict":
            st.error("Файл изменился после открытия редактора. Обновите список и откройте новость заново.")
        else:
            st.error("Сохранение не подтверждено: " + str(result.get("reason") or result.get("status")))

    st.markdown("**Удаление новости**")
    st.caption("Удаляется HTML-файл статьи и её записи из feed.json, rss.xml и sitemap.xml. Изображения не удаляются.")
    confirm_delete = st.checkbox(
        "Подтверждаю удаление этой новости с сайта",
        key="zmeelov_news_confirm_delete",
    )
    if st.button("Удалить новость", disabled=not confirm_delete, key="zmeelov_news_delete"):
        result = _news_editor_request(endpoint, invoke_key, manual_key, {"action": "news_delete", "slug": slug})
        if result.get("status") == "deleted":
            st.success("Новость удалена; ленты и карта сайта обновлены и проверены.")
            st.session_state.pop("zmeelov_news_current", None)
            st.session_state.pop("zmeelov_news_items", None)
            st.rerun()
        elif result.get("status") == "verification_pending":
            st.warning("Коммит создан, но повторная проверка не завершилась. Не повторяйте удаление.")
        elif result.get("status") == "conflict":
            st.error("Сайт изменился после открытия редактора. Обновите список и повторите проверку.")
        else:
            st.error("Удаление не подтверждено: " + str(result.get("reason") or result.get("status")))


def render_scheduler_reports(st: Any, db_path: str | Path, limit: int = 10) -> None:
    render_monitoring_budget_plan(st, db_path)
    render_news_management(st)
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
