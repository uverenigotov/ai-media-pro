"""Project website management and per-site SERP target assignments.

This module is intentionally isolated from Publishing and never calls SERP providers.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from .business_registry import (
    add_business_site,
    list_business_sites,
    list_businesses,
    set_business_site_active,
)
from .query_registry import (
    ensure_query_schema,
    list_query_targets,
    save_query_target,
    set_query_target_active,
)

SEARCH_ENGINES = ("google", "yandex")


def _connect(db_path: str | Path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_project_query_pairs(db_path: str | Path) -> int:
    """Ensure every active project-wide keyword has both Google and Yandex targets."""
    targets = list_query_targets(db_path, include_inactive=True)
    with _connect(db_path) as conn:
        common_ids = {
            int(row["target_id"])
            for row in conn.execute(
                "SELECT target_id FROM serp_project_common_queries"
            ).fetchall()
        }
    changed = 0
    for target in targets:
        if int(target["target_id"]) not in common_ids or not target["is_active"]:
            continue
        counterpart_engine = "google" if target["search_engine"] == "yandex" else "yandex"
        counterpart = next(
            (
                item for item in targets
                if int(item["business_id"]) == int(target["business_id"])
                and item["keyword"].strip().casefold() == target["keyword"].strip().casefold()
                and item["location_name"] == target["location_name"]
                and item["country_code"] == target["country_code"]
                and item["provider_region_id"] == target["provider_region_id"]
                and item["search_engine"] == counterpart_engine
                and item["language"] == target["language"]
            ),
            None,
        )
        if counterpart:
            # A case-insensitive match is sufficient to pair the engines, but
            # never rewrite the counterpart's unique-key fields. A differently
            # cased legacy row may coexist with an exact-case row; renaming it
            # here would collide with the UNIQUE constraint on serp_query_targets.
            counterpart_id = int(counterpart["target_id"])
            counterpart_needs_common = counterpart_id not in common_ids
            counterpart_needs_activation = not bool(counterpart["is_active"])
            if counterpart_needs_activation:
                set_query_target_active(db_path, counterpart_id, True)
            if counterpart_needs_common:
                with _connect(db_path) as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) "
                        "VALUES (?, CURRENT_TIMESTAMP)",
                        (counterpart_id,),
                    )
                common_ids.add(counterpart_id)
            if counterpart_needs_activation or counterpart_needs_common:
                changed += 1
        else:
            save_query_target(
                db_path,
                business_id=int(target["business_id"]),
                keyword=target["keyword"],
                location_name=target["location_name"],
                country_code=target["country_code"],
                provider_region_id=target["provider_region_id"],
                search_engine=counterpart_engine,
                language=target["language"],
                is_active=True,
                project_common=True,
            )
            changed += 1
    return changed


def _sync_common_assignments(
    db_path: str | Path, business_id: int | None = None
) -> int:
    clauses = ["sites.is_active=1", "settings.include_project_common=1", "targets.is_active=1"]
    params: list[Any] = []
    if business_id is not None:
        clauses.append("sites.business_id=?")
        params.append(int(business_id))
    with _connect(db_path) as conn:
        before = conn.total_changes
        conn.execute(
            f"""
            INSERT OR IGNORE INTO serp_site_query_assignments
                (site_id, target_id, assignment_scope)
            SELECT settings.site_id, common.target_id, 'project_common'
            FROM serp_site_monitor_settings settings
            JOIN serp_business_sites sites ON sites.site_id=settings.site_id
            JOIN serp_project_common_queries common
            JOIN serp_query_targets targets ON targets.target_id=common.target_id
            WHERE {' AND '.join(clauses)}
              AND targets.business_id=sites.business_id
            """,
            params,
        )
        return conn.total_changes - before


def ensure_site_management_schema(db_path: str | Path) -> None:
    """Create additive site settings and target links; preserve all existing history."""
    ensure_query_schema(db_path)
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS serp_site_monitor_settings (
                site_id INTEGER PRIMARY KEY,
                include_project_common INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (site_id) REFERENCES serp_business_sites(site_id)
            );
            CREATE TABLE IF NOT EXISTS serp_site_query_assignments (
                assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                assignment_scope TEXT NOT NULL CHECK(assignment_scope IN ('project_common','site_specific')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(site_id, target_id, assignment_scope),
                FOREIGN KEY (site_id) REFERENCES serp_business_sites(site_id),
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id)
            );
            CREATE INDEX IF NOT EXISTS idx_serp_site_query_target
                ON serp_site_query_assignments(target_id, site_id);
            """
        )
        # Existing sites predate these settings and inherit the project's existing
        # active query set. New sites receive an explicit choice at connection time.
        conn.execute(
            """
            INSERT OR IGNORE INTO serp_site_monitor_settings (site_id, include_project_common)
            SELECT site_id, 1 FROM serp_business_sites
            """
        )
        # Existing query targets were project-wide before site-level settings existed.
        # The project-common registry is seeded once by query_registry migration.
        conn.execute(
            """
            INSERT OR IGNORE INTO serp_site_query_assignments
                (site_id, target_id, assignment_scope)
            SELECT settings.site_id, common.target_id, 'project_common'
            FROM serp_site_monitor_settings AS settings
            JOIN serp_business_sites AS sites ON sites.site_id = settings.site_id
            JOIN serp_project_common_queries AS common
            JOIN serp_query_targets AS targets ON targets.target_id = common.target_id
            WHERE settings.include_project_common = 1 AND sites.is_active = 1
              AND targets.is_active = 1
              AND targets.business_id = sites.business_id
            """
        )
    _ensure_project_query_pairs(db_path)
    _sync_common_assignments(db_path)


def _set_site_common_setting(db_path: str | Path, site_id: int, enabled: bool) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO serp_site_monitor_settings
                (site_id, include_project_common, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(site_id) DO UPDATE SET
                include_project_common=excluded.include_project_common,
                updated_at=CURRENT_TIMESTAMP
            """,
            (int(site_id), int(bool(enabled))),
        )
        if enabled:
            conn.execute(
                """
                INSERT OR IGNORE INTO serp_site_query_assignments
                    (site_id, target_id, assignment_scope)
                SELECT sites.site_id, common.target_id, 'project_common'
                FROM serp_project_common_queries common
                JOIN serp_query_targets targets ON targets.target_id=common.target_id
                JOIN serp_business_sites sites ON sites.business_id=targets.business_id
                WHERE sites.site_id=? AND targets.is_active=1
                """,
                (int(site_id),),
            )
        else:
            conn.execute(
                """
                DELETE FROM serp_site_query_assignments
                WHERE site_id=? AND assignment_scope='project_common'
                """,
                (int(site_id),),
            )


def sync_project_common_targets(db_path: str | Path, business_id: int | None = None) -> int:
    """Pair active project-wide keywords and assign them only to opted-in sites in that project."""
    ensure_site_management_schema(db_path)
    _ensure_project_query_pairs(db_path)
    return _sync_common_assignments(db_path, business_id)


def _get_or_create_site_target(
    db_path: str | Path,
    *,
    business_id: int,
    keyword: str,
    location_name: str,
    country_code: str,
    search_engine: str,
    language: str = "ru",
) -> int:
    for target in list_query_targets(db_path, business_id=business_id, include_inactive=True):
        if (
            target["keyword"].strip().casefold() == keyword.strip().casefold()
            and target["location_name"].strip().casefold() == location_name.strip().casefold()
            and target["country_code"].upper() == country_code.upper()
            and target["search_engine"] == search_engine
            and target["language"] == language
            and not target.get("provider_region_id")
        ):
            if not target["is_active"]:
                set_query_target_active(db_path, int(target["target_id"]), True)
            return int(target["target_id"])
    return save_query_target(
        db_path,
        business_id=business_id,
        keyword=keyword,
        location_name=location_name,
        country_code=country_code,
        search_engine=search_engine,
        language=language,
        project_common=False,
    )


def _assign_target(db_path: str | Path, site_id: int, target_id: int, scope: str) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO serp_site_query_assignments
                (site_id, target_id, assignment_scope)
            VALUES (?, ?, ?)
            """,
            (int(site_id), int(target_id), scope),
        )


def connect_additional_site(
    db_path: str | Path,
    *,
    business_id: int,
    url: str,
    label: str,
    region: str,
    include_project_common: bool = True,
    individual_queries: list[str] | None = None,
    search_engines: tuple[str, ...] | list[str] = SEARCH_ENGINES,
    country_code: str = "RU",
    language: str = "ru",
) -> dict[str, Any]:
    """Register a site and create/link its goals without making external SERP calls."""
    ensure_site_management_schema(db_path)
    business = next(
        (item for item in list_businesses(db_path) if int(item["business_id"]) == int(business_id)),
        None,
    )
    if not business or not business["is_active"]:
        raise ValueError("Активный проект не найден.")
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("https://", "http://")):
        raise ValueError("Адрес сайта должен начинаться с https:// или http://.")
    engines = tuple(dict.fromkeys(str(item).strip().lower() for item in search_engines))
    if set(engines) != set(SEARCH_ENGINES):
        raise ValueError("Каждый запрос сайта должен иметь отдельные цели и в Google, и в Яндексе.")
    queries = list(dict.fromkeys(
        str(item).strip() for item in (individual_queries or []) if str(item).strip()
    ))
    if not include_project_common and not queries:
        raise ValueError("Выберите общие запросы проекта или добавьте индивидуальные запросы.")
    site_id = add_business_site(
        db_path,
        business_id=int(business_id),
        url=clean_url,
        label=str(label or "").strip() or clean_url,
        priority=100,
        is_primary=False,
    )
    _set_site_common_setting(db_path, site_id, include_project_common)
    if include_project_common:
        sync_project_common_targets(db_path, int(business_id))
    created_target_ids: list[int] = []
    for query in queries:
        for engine in engines:
            target_id = _get_or_create_site_target(
                db_path,
                business_id=int(business_id),
                keyword=query,
                location_name=str(region or business["region"] or "").strip(),
                country_code=country_code,
                search_engine=engine,
                language=language,
            )
            _assign_target(db_path, site_id, target_id, "site_specific")
            created_target_ids.append(target_id)
    return {
        "site_id": site_id,
        "target_ids": sorted(set(created_target_ids)),
        "individual_targets": len(set(created_target_ids)),
        "common_targets": sum(
            1 for row in list_site_query_assignments(db_path, site_id)
            if row["assignment_scope"] == "project_common"
        ),
    }


def clone_site_settings(
    db_path: str | Path,
    *,
    source_site_id: int,
    destination_site_id: int,
) -> int:
    """Copy common-query preference and individual query assignments to another site."""
    ensure_site_management_schema(db_path)
    with _connect(db_path) as conn:
        source = conn.execute(
            """
            SELECT source.business_id, settings.include_project_common
            FROM serp_business_sites source
            JOIN serp_site_monitor_settings settings ON settings.site_id=source.site_id
            WHERE source.site_id=?
            """,
            (int(source_site_id),),
        ).fetchone()
        destination = conn.execute(
            "SELECT business_id FROM serp_business_sites WHERE site_id=?",
            (int(destination_site_id),),
        ).fetchone()
        if not source or not destination:
            raise ValueError("Исходный или новый сайт не найден.")
        if int(source["business_id"]) != int(destination["business_id"]):
            raise ValueError("Клонировать настройки можно только внутри одного проекта.")
        include_common = bool(source["include_project_common"])
    _set_site_common_setting(db_path, int(destination_site_id), include_common)
    with _connect(db_path) as conn:
        before = conn.total_changes
        conn.execute(
            """
            INSERT OR IGNORE INTO serp_site_query_assignments
                (site_id, target_id, assignment_scope)
            SELECT ?, target_id, 'site_specific'
            FROM serp_site_query_assignments
            WHERE site_id=? AND assignment_scope='site_specific'
            """,
            (int(destination_site_id), int(source_site_id)),
        )
        copied = conn.total_changes - before
    return copied


def set_site_active(db_path: str | Path, site_id: int, is_active: bool) -> None:
    ensure_site_management_schema(db_path)
    set_business_site_active(db_path, int(site_id), bool(is_active))


def _normalized_site_domain(value: str) -> str:
    raw = str(value or "").strip()
    try:
        host = (urlsplit(raw if "://" in raw else f"https://{raw}").hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def register_owned_domain(
    db_path: str | Path,
    *,
    business_id: int,
    url: str,
    label: str = "",
) -> int:
    """Register a manually confirmed owned domain without enabling SERP monitoring."""
    ensure_site_management_schema(db_path)
    business = next(
        (item for item in list_businesses(db_path) if int(item["business_id"]) == int(business_id)),
        None,
    )
    if not business:
        raise ValueError("Проект не найден.")
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("https://", "http://")):
        raise ValueError("Адрес сайта должен начинаться с https:// или http://.")
    domain = _normalized_site_domain(clean_url)
    if not domain:
        raise ValueError("Не удалось определить домен сайта.")

    # Avoid resetting an existing active/monitored site when its domain is re-added.
    for existing in list_business_sites(db_path, int(business_id), include_inactive=True):
        if _normalized_site_domain(existing["url"]) == domain:
            return int(existing["site_id"])

    site_id = add_business_site(
        db_path,
        business_id=int(business_id),
        url=clean_url,
        label=str(label or "").strip() or domain,
        priority=100,
        is_primary=False,
    )
    # This is an ownership declaration only: no common or individual query
    # assignments, no monitoring, and no provider calls.
    _set_site_common_setting(db_path, site_id, False)
    set_business_site_active(db_path, site_id, False)
    return site_id


def list_site_query_assignments(
    db_path: str | Path, site_id: int | None = None
) -> list[dict[str, Any]]:
    ensure_site_management_schema(db_path)
    where = "WHERE a.site_id=?" if site_id is not None else ""
    params = [int(site_id)] if site_id is not None else []
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT a.site_id, a.target_id, a.assignment_scope,
                   t.keyword, t.location_name, t.country_code, t.search_engine,
                   t.language, t.is_active
            FROM serp_site_query_assignments a
            JOIN serp_query_targets t ON t.target_id=a.target_id
            {where}
            ORDER BY a.assignment_scope, t.keyword, t.search_engine
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def render_site_management(st, db_path: str | Path) -> None:
    """Render additional-site controls inside the existing Zmeelov project registry."""
    ensure_site_management_schema(db_path)
    sync_project_common_targets(db_path)
    businesses = [item for item in list_businesses(db_path, include_inactive=False) if item["is_active"]]
    if not businesses:
        return

    st.divider()
    st.markdown("#### Управление сайтами проекта")
    selected_business_id = st.selectbox(
        "Проект для управления сайтами",
        options=[int(item["business_id"]) for item in businesses],
        format_func=lambda value: next(
            item["name"] for item in businesses if int(item["business_id"]) == value
        ),
        key="zmeelov_site_management_business",
    )
    selected_business = next(
        item for item in businesses if int(item["business_id"]) == int(selected_business_id)
    )
    sites = list_business_sites(
        db_path, int(selected_business_id), include_inactive=True
    )
    assignments = {
        int(site["site_id"]): list_site_query_assignments(db_path, int(site["site_id"]))
        for site in sites
    }
    if sites:
        st.dataframe(
            [
                {
                    "Сайт": site["label"] or site["url"],
                    "Адрес": site["url"],
                    "Тип": "Основной" if site["is_primary"] else "Дополнительный",
                    "Общие запросы": "Да" if any(
                        row["assignment_scope"] == "project_common"
                        for row in assignments[int(site["site_id"])]
                    ) else "Нет",
                    "Индивидуальные запросы": sum(
                        1 for row in assignments[int(site["site_id"])]
                        if row["assignment_scope"] == "site_specific"
                    ),
                    "Статус": "Активен" if site["is_active"] else "Приостановлен",
                }
                for site in sites
            ],
            use_container_width=True,
            hide_index=True,
        )
        for site in sites:
            site_id = int(site["site_id"])
            action = "Приостановить" if site["is_active"] else "Возобновить"
            if st.button(
                f"{action}: {site['label'] or site['url']}",
                key=f"zmeelov_site_toggle_{site_id}",
            ):
                set_site_active(db_path, site_id, not bool(site["is_active"]))
                st.rerun()

    with st.expander("＋ Добавить собственный домен без мониторинга", expanded=False):
        st.caption(
            "Используйте для старых, временно отключённых или неработающих сайтов. "
            "Домен попадёт в реестр собственных сайтов, но поисковые цели создаваться не будут."
        )
        with st.form("zmeelov_register_owned_domain_form"):
            owned_label = st.text_input("Название собственного сайта", value="Собственный сайт")
            owned_url = st.text_input(
                "Домен или адрес сайта",
                placeholder="https://example.ru",
                key="zmeelov_owned_domain_url",
            )
            owned_submitted = st.form_submit_button("Добавить в собственные сайты")
        if owned_submitted:
            try:
                register_owned_domain(
                    db_path,
                    business_id=int(selected_business_id),
                    url=owned_url,
                    label=owned_label,
                )
                st.session_state["zmeelov_site_management_notice"] = (
                    "Домен внесён в реестр собственных сайтов. Мониторинг и SERP-запросы "
                    "для него не включены; при появлении в выдаче он не будет считаться конкурентом."
                )
                st.rerun()
            except (ValueError, sqlite3.IntegrityError) as exc:
                st.error(str(exc))

    with st.expander("＋ Подключить дополнительный сайт", expanded=False):
        with st.form("zmeelov_additional_site_form"):
            label = st.text_input("Название сайта", value="Дополнительный сайт")
            url = st.text_input("Адрес сайта", placeholder="https://example.ru")
            region = st.text_input(
                "Регион мониторинга", value=str(selected_business.get("region") or "Россия")
            )
            include_common = st.checkbox("Использовать общие запросы проекта", value=True)
            use_individual = st.checkbox("Добавить индивидуальные запросы сайта", value=False)
            query_text = st.text_area(
                "Индивидуальные запросы — по одному на строку",
                height=100,
                disabled=not use_individual,
            )
            st.info(
                "Каждый индивидуальный запрос автоматически получает отдельные цели "
                "Google и Яндекс."
            )
            submitted = st.form_submit_button("Подключить сайт")
        if submitted:
            try:
                queries = query_text.splitlines() if use_individual else []
                result = connect_additional_site(
                    db_path,
                    business_id=int(selected_business_id),
                    url=url,
                    label=label,
                    region=region,
                    include_project_common=include_common,
                    individual_queries=queries,
                )
                st.session_state["zmeelov_site_management_notice"] = (
                    f"Сайт подключён. Общих целей: {result['common_targets']}; "
                    f"индивидуальных целей: {result['individual_targets']}. "
                    "Внешние поисковые запросы не выполнялись."
                )
                st.rerun()
            except (ValueError, sqlite3.IntegrityError) as exc:
                st.error(str(exc))

    active_sites = [site for site in sites if site["is_active"]]
    if active_sites:
        with st.expander("⧉ Клонировать настройки сайта", expanded=False):
            with st.form("zmeelov_clone_site_settings_form"):
                source_site_id = st.selectbox(
                    "Скопировать настройки с сайта",
                    options=[int(site["site_id"]) for site in active_sites],
                    format_func=lambda value: next(
                        site["label"] or site["url"]
                        for site in active_sites if int(site["site_id"]) == value
                    ),
                )
                clone_label = st.text_input("Название нового сайта", value="Копия настроек сайта")
                clone_url = st.text_input("Адрес нового сайта", placeholder="https://example.ru")
                clone_submitted = st.form_submit_button("Создать сайт и скопировать настройки")
            if clone_submitted:
                try:
                    destination_site_id = add_business_site(
                        db_path,
                        business_id=int(selected_business_id),
                        url=clone_url,
                        label=clone_label,
                        priority=100,
                        is_primary=False,
                    )
                    copied = clone_site_settings(
                        db_path,
                        source_site_id=int(source_site_id),
                        destination_site_id=destination_site_id,
                    )
                    st.session_state["zmeelov_site_management_notice"] = (
                        f"Сайт создан. Скопировано индивидуальных привязок запросов: {copied}. "
                        "Общие запросы применены согласно настройке исходного сайта."
                    )
                    st.rerun()
                except (ValueError, sqlite3.IntegrityError) as exc:
                    st.error(str(exc))

    notice = st.session_state.get("zmeelov_site_management_notice")
    if notice:
        st.success(notice)
