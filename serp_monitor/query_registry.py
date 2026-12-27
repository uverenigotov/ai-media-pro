from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SEARCH_ENGINES = ("yandex", "google")

# The six Armavir phrases remain the initial local monitoring set.
DEFAULT_TARGETS = (
    ("armavirtele-remont", "ремонт телевизоров Армавир", "Армавир", "RU", "", "yandex", "ru", 1),
    ("armavirtele-remont", "ремонт LED телевизоров Армавир", "Армавир", "RU", "", "yandex", "ru", 1),
    ("armavirtele-remont", "ремонт LCD телевизоров Армавир", "Армавир", "RU", "", "yandex", "ru", 1),
    ("armavirtele-remont", "мастер по ремонту телевизоров Армавир", "Армавир", "RU", "", "yandex", "ru", 1),
    ("armavirtele-remont", "ремонт подсветки телевизора в Армавире", "Армавир", "RU", "", "yandex", "ru", 1),
    ("armavirtele-remont", "ремонт телевизора в Армавире", "Армавир", "RU", "", "yandex", "ru", 1),
    # Google targets are separate from Yandex and cover the same local keyword set.
    ("armavirtele-remont", "ремонт телевизора в Армавире", "Армавир", "RU", "", "google", "ru", 1),
    ("armavirtele-remont", "ремонт телевизоров Армавир", "Армавир", "RU", "", "google", "ru", 1),
    ("armavirtele-remont", "ремонт LED телевизоров Армавир", "Армавир", "RU", "", "google", "ru", 1),
    ("armavirtele-remont", "ремонт LCD телевизоров Армавир", "Армавир", "RU", "", "google", "ru", 1),
    ("armavirtele-remont", "мастер по ремонту телевизоров Армавир", "Армавир", "RU", "", "google", "ru", 1),
    ("armavirtele-remont", "ремонт подсветки телевизора в Армавире", "Армавир", "RU", "", "google", "ru", 1),
    # Vibe Coding: six user-approved core phrases, enabled for ongoing monitoring.
    # Geography remains the existing Russia-wide setting.
    ("vibe-coding", "Заказать сайт под ключ.", "Россия", "RU", "", "yandex", "ru", 0),
    ("vibe-coding", "Быстрый сайт на чистом коде.", "Россия", "RU", "", "yandex", "ru", 0),
    ("vibe-coding", "Генерация видео нейросетью.", "Россия", "RU", "", "yandex", "ru", 0),
    ("vibe-coding", "Генерация коротких видео.", "Россия", "RU", "", "yandex", "ru", 0),
    ("vibe-coding", "Заказать монтаж видео.", "Россия", "RU", "", "yandex", "ru", 0),
    ("vibe-coding", "Автоматизация бизнеса с помощью ИИ.", "Россия", "RU", "", "yandex", "ru", 0),
    # Matching Google targets remain separate and inactive.
    ("vibe-coding", "Заказать сайт под ключ.", "Россия", "RU", "", "google", "ru", 0),
    ("vibe-coding", "Быстрый сайт на чистом коде.", "Россия", "RU", "", "google", "ru", 0),
    ("vibe-coding", "Генерация видео нейросетью.", "Россия", "RU", "", "google", "ru", 0),
    ("vibe-coding", "Генерация коротких видео.", "Россия", "RU", "", "google", "ru", 0),
    ("vibe-coding", "Заказать монтаж видео.", "Россия", "RU", "", "google", "ru", 0),
    ("vibe-coding", "Автоматизация бизнеса с помощью ИИ.", "Россия", "RU", "", "google", "ru", 0),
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


def ensure_query_schema(db_path: str | Path) -> None:
    """Add an isolated query/geo/engine registry to the existing Zmeelov SQLite file."""
    from .business_registry import ensure_business_schema

    ensure_business_schema(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_query_targets (
                target_id INTEGER PRIMARY KEY AUTOINCREMENT,
                business_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                location_name TEXT NOT NULL,
                country_code TEXT NOT NULL DEFAULT '',
                provider_region_id TEXT NOT NULL DEFAULT '',
                search_engine TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'ru',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (business_id) REFERENCES serp_businesses(business_id),
                UNIQUE (business_id, keyword, location_name, country_code, provider_region_id, search_engine, language)
            )
            """
        )
        common_table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='serp_project_common_queries'"
        ).fetchone()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_project_common_queries (
                target_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL,
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id)
            )
            """
        )
        if not common_table_exists:
            conn.execute(
                "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) "
                "SELECT target_id, ? FROM serp_query_targets",
                (_now(),),
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_position_snapshots (
                snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                checked_at TEXT NOT NULL,
                position INTEGER,
                result_url TEXT NOT NULL DEFAULT '',
                result_title TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_serp_position_target_checked "
            "ON serp_position_snapshots(target_id, checked_at)"
        )
        business_rows = conn.execute(
            "SELECT business_id, slug FROM serp_businesses"
        ).fetchall()
        business_ids = {row["slug"]: row["business_id"] for row in business_rows}
        now = _now()

        # One-time rename of the fifth Armavir target in existing databases.
        # Update in place so target IDs, position history and assignments survive.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_query_registry_migrations (
                migration_key TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
        """)
        armavir_migration_key = "rename_armavir_home_repair_target_v1"
        armavir_migration_applied = conn.execute(
            "SELECT 1 FROM serp_query_registry_migrations WHERE migration_key=?",
            (armavir_migration_key,),
        ).fetchone()
        if not armavir_migration_applied:
            conn.execute(
                """
                UPDATE serp_query_targets
                SET keyword=?, updated_at=?
                WHERE business_id=? AND location_name='Армавир'
                  AND country_code='RU' AND language='ru'
                  AND search_engine IN ('yandex','google')
                  AND keyword='ремонт телевизоров на дому Армавир'
                """,
                (
                    "Армавир телеремонт, всё, что нужно для ремонта LED телевизоров",
                    now,
                    business_ids.get("armavirtele-remont"),
                ),
            )
            conn.execute(
                "INSERT INTO serp_query_registry_migrations (migration_key, applied_at) VALUES (?, ?)",
                (armavir_migration_key, now),
            )

        # Replace the obsolete Armavir phrase without re-labeling its history.
        # Old target IDs remain in place (inactive), while the new phrase receives
        # fresh Yandex and Google IDs and therefore a clean position history.
        replacement_migration_key = "replace_armavir_backlight_target_v2"
        replacement_migration_applied = conn.execute(
            "SELECT 1 FROM serp_query_registry_migrations WHERE migration_key=?",
            (replacement_migration_key,),
        ).fetchone()
        if not replacement_migration_applied:
            legacy_armavir_phrases = (
                "ремонт телевизоров на дому Армавир",
                "Армавир телеремонт, всё, что нужно для ремонта LED телевизоров",
            )
            for legacy_phrase in legacy_armavir_phrases:
                conn.execute(
                    """
                    UPDATE serp_query_targets
                    SET is_active=0, updated_at=?
                    WHERE business_id=? AND location_name='Армавир'
                      AND country_code='RU' AND language='ru'
                      AND search_engine IN ('yandex','google')
                      AND keyword=?
                    """,
                    (now, business_ids.get("armavirtele-remont"), legacy_phrase),
                )
                assignments_table_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='serp_site_query_assignments'"
                ).fetchone()
                if assignments_table_exists:
                    conn.execute(
                        """
                        DELETE FROM serp_site_query_assignments
                        WHERE target_id IN (
                            SELECT target_id FROM serp_query_targets
                            WHERE business_id=? AND location_name='Армавир'
                              AND country_code='RU' AND language='ru'
                              AND search_engine IN ('yandex','google')
                              AND keyword=?
                        )
                        """,
                        (business_ids.get("armavirtele-remont"), legacy_phrase),
                    )
                conn.execute(
                    """
                    DELETE FROM serp_project_common_queries
                    WHERE target_id IN (
                        SELECT target_id FROM serp_query_targets
                        WHERE business_id=? AND location_name='Армавир'
                          AND country_code='RU' AND language='ru'
                          AND search_engine IN ('yandex','google')
                          AND keyword=?
                    )
                    """,
                    (business_ids.get("armavirtele-remont"), legacy_phrase),
                )
            conn.execute(
                "INSERT INTO serp_query_registry_migrations (migration_key, applied_at) VALUES (?, ?)",
                (replacement_migration_key, now),
            )

        for slug, keyword, location, country, region_id, engine, language, active in DEFAULT_TARGETS:
            business_id = business_ids.get(slug)
            if business_id is None:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO serp_query_targets
                    (business_id, keyword, location_name, country_code,
                     provider_region_id, search_engine, language, is_active,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (business_id, keyword, location, country, region_id, engine,
                 language, active, now, now),
            )
            target_row = conn.execute(
                """
                SELECT target_id FROM serp_query_targets
                WHERE business_id=? AND keyword=? AND location_name=? AND country_code=?
                  AND provider_region_id=? AND search_engine=? AND language=?
                """,
                (business_id, keyword, location, country, region_id, engine, language),
            ).fetchone()
            if target_row:
                conn.execute(
                    "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                    (int(target_row["target_id"]), now),
                )

        # One-time migration: activate the six approved Vibe Coding phrases
        # for both engines in existing databases, without re-enabling targets
        # that an operator may intentionally disable later.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_query_registry_migrations (
                migration_key TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
        """)
        migration_key = "activate_vibe_coding_core_targets_v1"
        migration_applied = conn.execute(
            "SELECT 1 FROM serp_query_registry_migrations WHERE migration_key=?",
            (migration_key,),
        ).fetchone()
        if not migration_applied:
            vibe_phrases = (
                "Заказать сайт под ключ.",
                "Быстрый сайт на чистом коде.",
                "Генерация видео нейросетью.",
                "Генерация коротких видео.",
                "Заказать монтаж видео.",
                "Автоматизация бизнеса с помощью ИИ.",
            )
            placeholders = ",".join("?" for _ in vibe_phrases)
            conn.execute(
                f"""
                UPDATE serp_query_targets
                SET is_active=1, updated_at=?
                WHERE business_id=? AND location_name='Россия'
                  AND country_code='RU' AND language='ru'
                  AND search_engine IN ('yandex','google')
                  AND keyword IN ({placeholders})
                """,
                (now, business_ids.get("vibe-coding"), *vibe_phrases),
            )
            conn.execute(
                "INSERT INTO serp_query_registry_migrations (migration_key, applied_at) VALUES (?, ?)",
                (migration_key, now),
            )


def list_query_targets(
    db_path: str | Path,
    *,
    business_id: int | None = None,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    ensure_query_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if business_id is not None:
        clauses.append("t.business_id = ?")
        params.append(int(business_id))
    if not include_inactive:
        clauses.append("t.is_active = 1")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT t.*, b.name AS business_name, b.slug AS business_slug,
                   (SELECT COUNT(*) FROM serp_position_snapshots s
                    WHERE s.target_id = t.target_id) AS snapshot_count,
                   (SELECT MAX(checked_at) FROM serp_position_snapshots s
                    WHERE s.target_id = t.target_id) AS last_checked_at
            FROM serp_query_targets t
            JOIN serp_businesses b ON b.business_id = t.business_id
            {where}
            ORDER BY b.name COLLATE NOCASE, t.location_name, t.keyword, t.search_engine
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def save_query_target(
    db_path: str | Path,
    *,
    business_id: int,
    keyword: str,
    location_name: str,
    country_code: str,
    search_engine: str,
    language: str = "ru",
    provider_region_id: str = "",
    target_id: int | None = None,
    is_active: bool = True,
    project_common: bool = True,
) -> int:
    clean_keyword = str(keyword or "").strip()
    clean_location = str(location_name or "").strip()
    engine = str(search_engine or "").strip().lower()
    country = str(country_code or "").strip().upper()
    lang = str(language or "ru").strip().lower()
    region_id = str(provider_region_id or "").strip()
    if not clean_keyword:
        raise ValueError("Укажите поисковый запрос.")
    if not clean_location:
        raise ValueError("Укажите регион или страну мониторинга.")
    if engine not in SEARCH_ENGINES:
        raise ValueError("Поисковая система должна быть Yandex или Google.")
    if country and (len(country) != 2 or not country.isalpha()):
        raise ValueError("Код страны должен состоять из двух букв, например RU или KZ.")
    if not lang or len(lang) > 12:
        raise ValueError("Укажите корректный язык поиска.")
    ensure_query_schema(db_path)
    now = _now()
    with _connect(db_path) as conn:
        if not conn.execute(
            "SELECT 1 FROM serp_businesses WHERE business_id = ?",
            (int(business_id),),
        ).fetchone():
            raise ValueError("Выбранный бизнес не найден.")
        values = (
            int(business_id), clean_keyword, clean_location, country,
            region_id, engine, lang, int(bool(is_active)), now,
        )
        if target_id is None:
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO serp_query_targets
                        (business_id, keyword, location_name, country_code,
                         provider_region_id, search_engine, language, is_active,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values[:8] + (now, now),
                )
                new_target_id = int(cursor.lastrowid)
                if project_common:
                    conn.execute(
                        "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                        (new_target_id, now),
                    )
                return new_target_id
            except sqlite3.IntegrityError as exc:
                raise ValueError("Такой запрос для этого бизнеса, региона и поисковика уже есть.") from exc

        try:
            cursor = conn.execute(
                """
                UPDATE serp_query_targets
                SET business_id=?, keyword=?, location_name=?, country_code=?,
                    provider_region_id=?, search_engine=?, language=?, is_active=?, updated_at=?
                WHERE target_id=?
                """,
                values + (int(target_id),),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Такой запрос для этого бизнеса, региона и поисковика уже есть.") from exc
        if cursor.rowcount != 1:
            raise ValueError("Набор мониторинга не найден.")
        if project_common:
            conn.execute(
                "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                (int(target_id), now),
            )
        return int(target_id)


def set_query_target_active(db_path: str | Path, target_id: int, is_active: bool) -> None:
    ensure_query_schema(db_path)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE serp_query_targets SET is_active=?, updated_at=? WHERE target_id=?",
            (int(bool(is_active)), _now(), int(target_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("Набор мониторинга не найден.")


def save_position_snapshot(
    db_path: str | Path,
    *,
    target_id: int,
    position: int | None,
    source: str,
    result_url: str = "",
    result_title: str = "",
    checked_at: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> int:
    """Store a provider result against its exact query/geo/engine target."""
    ensure_query_schema(db_path)
    if position is not None and (isinstance(position, bool) or int(position) < 1):
        raise ValueError("Позиция должна быть положительным целым числом или пустой.")
    timestamp = str(checked_at or _now()).strip()
    source_name = str(source or "").strip()
    if not source_name:
        raise ValueError("Укажите источник проверки позиции.")
    payload = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)
    with _connect(db_path) as conn:
        if not conn.execute(
            "SELECT 1 FROM serp_query_targets WHERE target_id=?",
            (int(target_id),),
        ).fetchone():
            raise ValueError("Набор мониторинга не найден.")
        cursor = conn.execute(
            """
            INSERT INTO serp_position_snapshots
                (target_id, checked_at, position, result_url, result_title, source, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (int(target_id), timestamp, int(position) if position is not None else None,
             str(result_url or "").strip(), str(result_title or "").strip(),
             source_name, payload),
        )
        return int(cursor.lastrowid)


def list_position_history(db_path: str | Path, target_id: int) -> list[dict[str, Any]]:
    ensure_query_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT snapshot_id, target_id, checked_at, position, result_url,
                   result_title, source, metadata_json
            FROM serp_position_snapshots
            WHERE target_id=?
            ORDER BY checked_at, snapshot_id
            """,
            (int(target_id),),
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


def render_query_registry(st, db_path: str | Path) -> None:
    """Manage query targets; does not execute external SERP requests."""
    from .business_registry import list_businesses

    ensure_query_schema(db_path)
    st.markdown("#### Поисковые запросы и география мониторинга")
    st.caption(
        "Каждая запись привязана к бизнесу, региону/стране и поисковой системе. "
        "СНГ задаётся отдельными странами, чтобы не смешивать разные геозоны."
    )
    from .query_audit import render_query_registry_audit
    render_query_registry_audit(st, db_path)
    businesses = [item for item in list_businesses(db_path, include_inactive=False)]
    if not businesses:
        st.info("Сначала добавьте активный бизнес.")
        return
    targets = list_query_targets(db_path)
    st.dataframe(
        [{
            "Проект": row["business_name"],
            "Поисковый запрос": row["keyword"],
            "Регион": row["location_name"],
            "Страна": row["country_code"] or "—",
            "Поисковик": row["search_engine"].title(),
            "Язык": row["language"],
            "Состояние": "Активен" if row["is_active"] else "Черновик",
            "Снимков": row["snapshot_count"],
            "Последняя проверка": row["last_checked_at"] or "Ещё не проверялся",
        } for row in targets],
        use_container_width=True,
        hide_index=True,
    )
    with st.expander("➕ Добавить поисковый запрос / регион"):
        with st.form("serp_add_query_target_form"):
            business_id = st.selectbox(
                "Проект",
                options=[item["business_id"] for item in businesses],
                format_func=lambda value: next(item["name"] for item in businesses if item["business_id"] == value),
            )
            keyword = st.text_input("Поисковый запрос")
            location = st.text_input("Регион / страна", placeholder="Армавир, Россия, Казахстан…")
            country = st.text_input("Код страны", value="RU", max_chars=2)
            engine = st.selectbox("Поисковая система", options=list(SEARCH_ENGINES),
                                  format_func=lambda value: value.title())
            language = st.text_input("Язык поиска", value="ru", max_chars=12)
            region_id = st.text_input("ID региона у SERP-провайдера (если известен)")
            active = st.checkbox("Включить в будущий мониторинг", value=True)
            submitted = st.form_submit_button("Сохранить набор")
        if submitted:
            try:
                save_query_target(
                    db_path, business_id=business_id, keyword=keyword,
                    location_name=location, country_code=country,
                    search_engine=engine, language=language,
                    provider_region_id=region_id, is_active=active,
                )
                st.success("Набор мониторинга сохранён.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    if targets:
        st.markdown("#### Управление наборами")
        target_ids = [row["target_id"] for row in targets]
        selected_id = st.selectbox(
            "Выберите набор",
            options=target_ids,
            format_func=lambda value: next(
                f'{row["business_name"]}: {row["keyword"]} · {row["location_name"]} · {row["search_engine"]}'
                for row in targets if row["target_id"] == value
            ),
            key="serp_query_target_selected",
        )
        selected = next(row for row in targets if row["target_id"] == selected_id)
        desired_active = st.checkbox(
            "Набор активен",
            value=bool(selected["is_active"]),
            key=f"serp_query_target_active_{selected_id}",
        )
        if desired_active != bool(selected["is_active"]):
            if st.button("Сохранить состояние набора", key="serp_query_target_save_active"):
                set_query_target_active(db_path, selected_id, desired_active)
                st.success("Состояние набора обновлено.")
                st.rerun()
        history = list_position_history(db_path, selected_id)
        if history:
            st.caption("История позиций по выбранному запросу, региону и поисковику.")
            st.dataframe(history, use_container_width=True, hide_index=True)
        else:
            st.caption("История позиций появится после подключения SERP-источника.")
