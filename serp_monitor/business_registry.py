from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_BUSINESSES = (
    {
        "slug": "armavirtele-remont",
        "name": "Армавиртелеремонт",
        "website": "https://armavirteleremont.github.io/remontledtv/",
        "category": "Ремонт телевизоров",
        "region": "Армавир",
    },
    {
        "slug": "vibe-coding",
        "name": "Vibe Coding",
        "website": "https://uverenigotov.github.io/vibe-coding/",
        "category": "Создание сайтов и AI-разработка",
        "region": "Уточняется",
    },
)

# Existing configured websites for the two pre-existing projects.
# New projects receive only their primary website; additional sites are added in the UI.
DEFAULT_BUSINESS_SITES = (
    {
        "business_slug": "vibe-coding",
        "url": "https://uverenigotov.github.io/vibe-coding/",
        "label": "Vibe Coding — основной сайт",
        "site_type": "website",
        "priority": 1,
        "is_primary": True,
    },
    {
        "business_slug": "armavirtele-remont",
        "url": "https://armavirteleremont.github.io/remontledtv/",
        "label": "GitHub Pages — основной сайт",
        "site_type": "website",
        "priority": 1,
        "is_primary": True,
    },
    {
        "business_slug": "armavirtele-remont",
        "url": "http://parfiloff.wixsite.com/armavirteleremont",
        "label": "Wix — дополнительный сайт",
        "site_type": "website",
        "priority": 2,
        "is_primary": False,
    },
    {
        "business_slug": "armavirtele-remont",
        "url": "https://armavirteleremont-tuapsinskaja-503.clients.site/",
        "label": "Clients.site — Туапсинская",
        "site_type": "business_landing",
        "priority": 3,
        "is_primary": False,
    },
    {
        "business_slug": "armavirtele-remont",
        "url": "https://remontledtv.clients.site/",
        "label": "Clients.site — remontledtv",
        "site_type": "business_landing",
        "priority": 4,
        "is_primary": False,
    },
)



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


def ensure_business_schema(db_path: str | Path) -> None:
    """Create the isolated registry and seed the two already identified businesses."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_businesses (
                business_id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                website TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                region TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_campaign_assignments (
                campaign_id TEXT PRIMARY KEY,
                business_id INTEGER NOT NULL,
                campaign_name TEXT NOT NULL DEFAULT '',
                assigned_at TEXT NOT NULL,
                FOREIGN KEY (business_id) REFERENCES serp_businesses(business_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_business_sites (
                site_id INTEGER PRIMARY KEY AUTOINCREMENT,
                business_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                site_type TEXT NOT NULL DEFAULT 'website',
                priority INTEGER NOT NULL DEFAULT 100,
                is_primary INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (business_id) REFERENCES serp_businesses(business_id),
                UNIQUE (business_id, url)
            )
            """
        )
        now = _now()
        for item in DEFAULT_BUSINESSES:
            conn.execute(
                """
                INSERT OR IGNORE INTO serp_businesses
                    (slug, name, website, category, region, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    item["slug"], item["name"], item["website"],
                    item["category"], item["region"], now, now,
                ),
            )
        business_ids = {
            row["slug"]: row["business_id"]
            for row in conn.execute("SELECT business_id, slug FROM serp_businesses").fetchall()
        }
        for site in DEFAULT_BUSINESS_SITES:
            business_id = business_ids.get(site["business_slug"])
            if business_id is None:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO serp_business_sites
                    (business_id, url, label, site_type, priority, is_primary,
                     is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (business_id, site["url"], site["label"], site["site_type"],
                 site["priority"], int(site["is_primary"]), now, now),
            )


def add_business_site(
    db_path: str | Path,
    *,
    business_id: int,
    url: str,
    label: str = "",
    site_type: str = "website",
    priority: int = 100,
    is_primary: bool = False,
) -> int:
    """Register another website for any existing project/business."""
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("https://", "http://")):
        raise ValueError("Адрес сайта должен начинаться с https:// или http://.")
    now = _now()
    with _connect(db_path) as conn:
        exists = conn.execute("SELECT 1 FROM serp_businesses WHERE business_id = ?", (int(business_id),)).fetchone()
        if not exists:
            raise ValueError("Проект или бизнес не найден.")
        if is_primary:
            conn.execute("UPDATE serp_business_sites SET is_primary = 0 WHERE business_id = ?", (int(business_id),))
        conn.execute(
            """
            INSERT INTO serp_business_sites
                (business_id, url, label, site_type, priority, is_primary, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(business_id, url) DO UPDATE SET
                label=excluded.label, site_type=excluded.site_type, priority=excluded.priority,
                is_primary=excluded.is_primary, is_active=1, updated_at=excluded.updated_at
            """,
            (int(business_id), clean_url, str(label or "").strip(), str(site_type or "website").strip(),
             int(priority), int(bool(is_primary)), now, now),
        )
        row = conn.execute("SELECT site_id FROM serp_business_sites WHERE business_id=? AND url=?",
                           (int(business_id), clean_url)).fetchone()
        return int(row["site_id"])


def set_business_site_active(
    db_path: str | Path,
    site_id: int,
    is_active: bool,
) -> None:
    """Pause or resume one website without deleting its settings or history."""
    ensure_business_schema(db_path)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE serp_business_sites SET is_active=?, updated_at=? WHERE site_id=?",
            (int(bool(is_active)), _now(), int(site_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("Сайт проекта не найден.")


def list_business_sites(
    db_path: str | Path,
    business_id: int | None = None,
    *,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    """List independently tracked websites attached to a business."""
    ensure_business_schema(db_path)
    clauses = [] if include_inactive else ["s.is_active = 1"]
    params: list[Any] = []
    if business_id is not None:
        clauses.append("s.business_id = ?")
        params.append(int(business_id))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT s.*, b.name AS business_name, b.slug AS business_slug,
                   b.category AS business_category, b.region AS business_region
            FROM serp_business_sites AS s
            JOIN serp_businesses AS b ON b.business_id = s.business_id
            """ + where + "\nORDER BY b.name COLLATE NOCASE, s.priority, s.site_id",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_businesses(db_path: str | Path, include_inactive: bool = True) -> list[dict[str, Any]]:
    ensure_business_schema(db_path)
    where = "" if include_inactive else "WHERE b.is_active = 1"
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT b.*, COUNT(a.campaign_id) AS campaign_count
            FROM serp_businesses AS b
            LEFT JOIN serp_campaign_assignments AS a ON a.business_id = b.business_id
            {where}
            GROUP BY b.business_id
            ORDER BY b.is_active DESC, b.name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def save_business(
    db_path: str | Path,
    *,
    name: str,
    website: str = "",
    category: str = "",
    region: str = "",
    business_id: int | None = None,
    is_active: bool = True,
) -> int:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Укажите название бизнеса.")
    clean_website = str(website or "").strip()
    if clean_website and not clean_website.startswith(("https://", "http://")):
        raise ValueError("Адрес сайта должен начинаться с https:// или http://.")
    now = _now()
    with _connect(db_path) as conn:
        if business_id is None:
            slug_base = "".join(
                char.lower() if char.isalnum() else "-"
                for char in clean_name
            ).strip("-")
            slug = "-".join(part for part in slug_base.split("-") if part) or "business"
            candidate = slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM serp_businesses WHERE slug = ?", (candidate,)
            ).fetchone():
                candidate = f"{slug}-{suffix}"
                suffix += 1
            cursor = conn.execute(
                """
                INSERT INTO serp_businesses
                    (slug, name, website, category, region, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate, clean_name, clean_website, str(category or "").strip(),
                    str(region or "").strip(), int(bool(is_active)), now, now,
                ),
            )
            new_business_id = int(cursor.lastrowid)
            if clean_website:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO serp_business_sites
                        (business_id, url, label, site_type, priority, is_primary,
                         is_active, created_at, updated_at)
                    VALUES (?, ?, 'Основной сайт проекта', 'website', 1, 1, 1, ?, ?)
                    """,
                    (new_business_id, clean_website, now, now),
                )
            return new_business_id

        cursor = conn.execute(
            """
            UPDATE serp_businesses
            SET name = ?, website = ?, category = ?, region = ?,
                is_active = ?, updated_at = ?
            WHERE business_id = ?
            """,
            (
                clean_name, clean_website, str(category or "").strip(),
                str(region or "").strip(), int(bool(is_active)), now, int(business_id),
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("Бизнес не найден.")
        return int(business_id)


def assign_campaign(
    db_path: str | Path,
    *,
    campaign_id: str,
    business_id: int,
    campaign_name: str = "",
) -> None:
    clean_id = str(campaign_id or "").strip()
    if not clean_id.isdigit():
        raise ValueError("ID кампании должен состоять только из цифр.")
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM serp_businesses WHERE business_id = ?",
            (int(business_id),),
        ).fetchone()
        if not exists:
            raise ValueError("Выбранный бизнес не найден.")
        conn.execute(
            """
            INSERT INTO serp_campaign_assignments
                (campaign_id, business_id, campaign_name, assigned_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(campaign_id) DO UPDATE SET
                business_id = excluded.business_id,
                campaign_name = excluded.campaign_name,
                assigned_at = excluded.assigned_at
            """,
            (clean_id, int(business_id), str(campaign_name or "").strip(), _now()),
        )


def list_campaign_assignments(db_path: str | Path) -> list[dict[str, Any]]:
    ensure_business_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT a.campaign_id, a.campaign_name, a.assigned_at,
                   b.business_id, b.name AS business_name, b.slug AS business_slug
            FROM serp_campaign_assignments AS a
            JOIN serp_businesses AS b ON b.business_id = a.business_id
            ORDER BY b.name COLLATE NOCASE, a.campaign_id
            """
        ).fetchall()
    return [dict(row) for row in rows]


def normalize_campaign_options(campaigns: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Normalize API campaign data for safe, explicit internal assignment."""
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in campaigns or []:
        if not isinstance(item, dict):
            continue
        campaign_id = str(item.get("Id") or "").strip()
        if not campaign_id.isdigit() or campaign_id in seen:
            continue
        campaign_name = str(item.get("Name") or "").strip()
        result.append({
            "campaign_id": campaign_id,
            "campaign_name": campaign_name,
            "label": f"{campaign_id} — {campaign_name or 'Без названия'}",
        })
        seen.add(campaign_id)
    return result


def render_business_registry(st, db_path: str | Path, campaigns: list[dict[str, Any]] | None = None) -> None:
    """Render the multi-business registry inside the existing Zmeelov page."""
    ensure_business_schema(db_path)
    st.markdown("#### Бизнесы в одном рекламном кабинете")
    st.caption(
        "Баланс Яндекс.Директа общий. Здесь разделяются проекты, кампании и аналитика, "
        "а не создаются отдельные рекламные счета."
    )

    businesses = list_businesses(db_path)
    active = [item for item in businesses if item["is_active"]]
    st.dataframe(
        [
            {
                "Бизнес": item["name"],
                "Сайт": item["website"] or "Не указан",
                "Направление": item["category"] or "Не указано",
                "Регион": item["region"] or "Не указан",
                "Кампаний привязано": item["campaign_count"],
                "Статус": "Активен" if item["is_active"] else "Архив",
            }
            for item in businesses
        ],
        use_container_width=True,
        hide_index=True,
    )

    site_rows = list_business_sites(db_path)
    st.markdown("#### Сайты и площадки проектов")
    st.caption(
        "Каждый сайт учитывается отдельно. Приоритет — порядок первоначальной проверки, "
        "а не подтверждённая позиция в поисковой выдаче."
    )
    st.dataframe(
        [
            {
                "Бизнес": item["business_name"],
                "Сайт": item["url"],
                "Описание": item["label"],
                "Приоритет проверки": item["priority"],
                "Основной": "Да" if item["is_primary"] else "Нет",
            }
            for item in site_rows
        ],
        use_container_width=True,
        hide_index=True,
    )

    with st.expander("➕ Добавить новый бизнес"):
        with st.form("serp_add_business_form"):
            name = st.text_input("Название бизнеса")
            website = st.text_input("Сайт", placeholder="https://example.ru")
            category = st.text_input("Направление / услуги")
            region = st.text_input("Регион продвижения")
            submitted = st.form_submit_button("Добавить бизнес")
        if submitted:
            try:
                save_business(
                    db_path, name=name, website=website,
                    category=category, region=region,
                )
                st.success("Бизнес добавлен. История и настройки других проектов не затронуты.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

    if businesses:
        st.markdown("#### Карточка и настройки бизнеса")
        selected_id = st.selectbox(
            "Выберите бизнес для изменения",
            options=[item["business_id"] for item in businesses],
            format_func=lambda value: next(
                item["name"] for item in businesses if item["business_id"] == value
            ),
            key="serp_selected_business",
        )
        selected = next(item for item in businesses if item["business_id"] == selected_id)
        with st.form("serp_edit_business_form"):
            edit_name = st.text_input("Название", value=selected["name"])
            edit_website = st.text_input("Сайт", value=selected["website"])
            edit_category = st.text_input("Направление / услуги", value=selected["category"])
            edit_region = st.text_input("Регион", value=selected["region"])
            edit_active = st.checkbox("Бизнес активен", value=bool(selected["is_active"]))
            edit_submitted = st.form_submit_button("Сохранить карточку")
        if edit_submitted:
            try:
                save_business(
                    db_path, business_id=selected_id, name=edit_name,
                    website=edit_website, category=edit_category,
                    region=edit_region, is_active=edit_active,
                )
                st.success("Карточка бизнеса обновлена.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

    st.markdown("#### Привязка кампаний к бизнесам")
    api_campaigns = normalize_campaign_options(campaigns)
    if api_campaigns:
        st.caption(
            "Выберите кампанию из списка, полученного напрямую из Яндекс.Директа. "
            "Сохраняется только внутренняя привязка в AI MEDIA PRO."
        )
    else:
        st.caption(
            "Сначала загрузите кампании кнопкой «Проверить подключение и загрузить кампании». "
            "До этого можно указать ID вручную."
        )
    if active:
        with st.form("serp_assign_campaign_form"):
            campaign_business_id = st.selectbox(
                "К какому бизнесу относится кампания",
                options=[item["business_id"] for item in active],
                format_func=lambda value: next(
                    item["name"] for item in active if item["business_id"] == value
                ),
            )
            if api_campaigns:
                campaign_labels = [item["label"] for item in api_campaigns]
                selected_campaign_label = st.selectbox(
                    "Кампания из Яндекс.Директа",
                    options=campaign_labels,
                )
                selected_campaign = next(
                    item for item in api_campaigns if item["label"] == selected_campaign_label
                )
                campaign_id = selected_campaign["campaign_id"]
                campaign_name = selected_campaign["campaign_name"]
                st.caption(f"ID кампании: {campaign_id}")
            else:
                campaign_id = st.text_input("ID кампании Яндекс.Директа")
                campaign_name = st.text_input("Название кампании (для удобства)")
            assign_submitted = st.form_submit_button("Сохранить привязку")
        if assign_submitted:
            try:
                assign_campaign(
                    db_path, campaign_id=campaign_id,
                    business_id=campaign_business_id, campaign_name=campaign_name,
                )
                st.success("Привязка сохранена только во внутреннем реестре AI MEDIA PRO.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

    assignments = list_campaign_assignments(db_path)
    if assignments:
        st.dataframe(
            [
                {
                    "ID кампании": item["campaign_id"],
                    "Название кампании": item["campaign_name"] or "Не указано",
                    "Бизнес": item["business_name"],
                }
                for item in assignments
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Кампании пока не привязаны. После подключения чтения API сопоставим их с бизнесами.")

    # Keep additional-site controls inside the existing Zmeelov business registry.
    # The protected application entry point remains unchanged.
    from .site_management import render_site_management
    render_site_management(st, db_path)
