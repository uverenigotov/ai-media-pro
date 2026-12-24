from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class PublishingUiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "publishing.sqlite3"
        self.media_dir = self.root / "publishing_media"
        self.previous_env = {
            key: os.environ.get(key)
            for key in ("PUBLISHING_DB_PATH", "PUBLISHING_MEDIA_DIR", "PUBLISHING_TIMEZONE")
        }
        os.environ["PUBLISHING_DB_PATH"] = str(self.db_path)
        os.environ["PUBLISHING_MEDIA_DIR"] = str(self.media_dir)
        os.environ["PUBLISHING_TIMEZONE"] = "Europe/Moscow"

        # AppTest executes this tiny entry point through Streamlit's real
        # script runner while keeping all database/media writes in temp storage.
        self.app_script = self.root / "app.py"
        self.app_script.write_text(
            "from pathlib import Path\n"
            "import pandas as pd\n"
            "import streamlit as st\n"
            "from media_library import ensure_media_schema\n"
            "from publishing.integrated_ui import render_publications_ui\n"
            f"root = Path({str(self.root)!r})\n"
            "st.session_state['pub_mode_manual'] = 'Запланировать'\n"
            "main_db = root / 'main.sqlite3'\n"
            "ensure_media_schema(main_db, root)\n"
            "render_publications_ui(root, main_db, pd.DataFrame())\n",
            encoding="utf-8",
        )

    def tearDown(self):
        for key, value in self.previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def test_ui_saves_a_draft_without_sending(self):
        from streamlit.testing.v1 import AppTest
        from publishing.store import list_jobs

        draft_script = self.root / "draft_app.py"
        draft_script.write_text(
            "from pathlib import Path\n"
            "import pandas as pd\n"
            "import streamlit as st\n"
            "from media_library import ensure_media_schema\n"
            "from publishing.integrated_ui import render_publications_ui\n"
            f"root = Path({str(self.root)!r})\n"
            "main_db = root / 'main.sqlite3'\n"
            "ensure_media_schema(main_db, root)\n"
            "render_publications_ui(root, main_db, pd.DataFrame())\n",
            encoding="utf-8",
        )
        app = AppTest.from_file(str(draft_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        app.text_input(key="pub_title_manual").set_value("UI smoke draft")
        app.text_area(key="pub_caption_manual").set_value("Test caption")
        app.multiselect(key="pub_platforms_manual").set_value(["Telegram"])
        submit = next(item for item in app.button if item.label == "💾 Сохранить подготовку")
        submit.click().run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        # The UI intentionally calls st.rerun() after saving, so the transient
        # success banner may not remain in AppTest's final rendered tree.
        jobs = list_jobs(self.db_path)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "telegram")
        self.assertEqual(jobs[0]["status"], "draft")
        self.assertEqual(jobs[0]["title"], "UI smoke draft")

    def test_existing_media_library_asset_can_be_attached_without_moving_original(self):
        from streamlit.testing.v1 import AppTest
        import json
        from media_library import ensure_media_schema, get_media_root, list_media_assets, read_media_asset, save_asset_bytes
        from publishing.store import list_jobs

        main_db = self.root / "main.sqlite3"
        app_dir = self.root / "app"
        app_dir.mkdir(exist_ok=True)
        ensure_media_schema(main_db, app_dir)
        png_bytes = bytes.fromhex("89504e470d0a1a0a") + b"test-image-payload"
        asset = save_asset_bytes(
            main_db, app_dir, png_bytes,
            original_name="campaign-cover.png",
            mime_type="image/png",
        )
        original_path = get_media_root(app_dir) / asset["stored_name"]

        media_script = self.root / "media_app.py"
        media_script.write_text(
            "from pathlib import Path\n"
            "import pandas as pd\n"
            "import streamlit as st\n"
            "from media_library import ensure_media_schema\n"
            "from publishing.integrated_ui import render_publications_ui\n"
            f"root = Path({str(app_dir)!r})\n"
            f"main_db = Path({str(main_db)!r})\n"
            "ensure_media_schema(main_db, root)\n"
            "render_publications_ui(root, main_db, pd.DataFrame())\n",
            encoding="utf-8",
        )
        app = AppTest.from_file(str(media_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        asset_label = f"{asset['original_name']} · {asset['id'][:8]}"
        app.selectbox(key="pub_asset_manual").set_value(asset_label)
        app.text_input(key="pub_title_manual").set_value("Post with media")
        app.text_area(key="pub_caption_manual").set_value("Caption")
        app.multiselect(key="pub_platforms_manual").set_value(["Telegram"])
        next(item for item in app.button if item.label == "💾 Сохранить подготовку").click()
        app.run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        jobs = list_jobs(self.db_path)
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0]["media_key"])
        self.assertEqual(jobs[0]["media_name"], "campaign-cover.png")
        payload = json.loads(jobs[0]["platform_payload"])
        self.assertEqual(payload["source_media_asset_id"], asset["id"])
        self.assertEqual(payload["source_media_sha256"], asset["sha256"])
        self.assertTrue(original_path.is_file())
        self.assertEqual(read_media_asset(app_dir, asset), png_bytes)
        self.assertEqual(len(list_media_assets(main_db)), 1)

    def test_media_library_gif_and_legacy_png_types_are_supported(self):
        from publishing.integrated_ui import _asset_media_type, _asset_upload_name

        gif_asset = {
            "mime_type": "image/gif",
            "original_name": "Gemini_Generated_Gif_xxse86xxse86xxse.gif",
        }
        legacy_png_asset = {
            "mime_type": "application/octet-stream",
            "original_name": "AI_Media_pro.png",
        }

        self.assertEqual(_asset_media_type(gif_asset), "image/gif")
        self.assertEqual(_asset_upload_name(gif_asset), gif_asset["original_name"])
        self.assertEqual(_asset_media_type(legacy_png_asset), "image/png")
        self.assertEqual(_asset_upload_name(legacy_png_asset), "AI_Media_pro.png")

    def test_isolated_preview_entrypoint_runs(self):
        from streamlit.testing.v1 import AppTest

        preview_data = self.root / "isolated_preview_data"
        keys = ("PUBLISHING_PREVIEW_DATA_DIR", "PUBLISHING_DB_PATH", "PUBLISHING_MEDIA_DIR")
        previous = {key: os.environ.get(key) for key in keys}
        try:
            os.environ["PUBLISHING_PREVIEW_DATA_DIR"] = str(preview_data)
            os.environ.pop("PUBLISHING_DB_PATH", None)
            os.environ.pop("PUBLISHING_MEDIA_DIR", None)
            entrypoint = Path(__file__).resolve().parents[1] / "publishing_preview.py"
            app = AppTest.from_file(str(entrypoint), default_timeout=20).run()
            self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
            self.assertTrue(any("ТЕСТОВОЕ ПРИЛОЖЕНИЕ" in item.value for item in app.warning))
            self.assertTrue((preview_data / "smm_planner_preview.sqlite3").is_file())
            self.assertTrue((preview_data / "publishing.sqlite3").is_file())
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


    def test_vk_connection_check_is_visible_and_read_only(self):
        from streamlit.testing.v1 import AppTest

        def connection_state(platform_id):
            return {
                "platform_id": platform_id,
                "status": "credentials_present_unverified" if platform_id == "vk" else "not_configured",
                "credentials_present": platform_id == "vk",
                "verified": False,
                "network_checked": False,
            }

        expected = {
            "platform_id": "vk",
            "status": "verified",
            "verified": True,
            "network_checked": True,
            "can_publish": False,
            "details": {
                "account_name": "Test VK community",
                "account_id": 123,
                "can_publish": False,
            },
        }
        with (
            patch("publishing.integrated_ui.get_connection_state", side_effect=connection_state),
            patch("publishing.integrated_ui.verify_connection", return_value=expected) as verify,
        ):
            app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
            self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
            check_button = next(
                item for item in app.button
                if item.label == "🔎 Проверить VK API (только чтение)"
            )
            check_button.click().run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        verify.assert_called_once_with("vk")
        self.assertTrue(any("Подключение VK подтверждено" in item.value for item in app.success))
        self.assertTrue(any("публикация не выполнялась" in item.value for item in app.success))

    def test_database_and_file_storage_diagnostics_remain_visible_on_queue_error(self):
        from streamlit.testing.v1 import AppTest

        with (
            patch("publishing.integrated_ui.get_storage_provider", return_value="yandex_disk"),
            patch(
                "publishing.integrated_ui.check_connection",
                return_value={
                    "total": 16,
                    "files_count": 16,
                    "folders_count": 0,
                    "upload_link_checked": True,
                    "download_link_checked": True,
                    "upload_bytes_sent": False,
                },
            ) as storage_check,
            patch(
                "publishing.integrated_ui.initialize_queue",
                side_effect=RuntimeError("simulated queue initialization failure"),
            ),
        ):
            app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
            self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
            self.assertTrue(any(
                "База публикаций доступна · локальная SQLite · SELECT 1 подтверждён."
                in item.value for item in app.success
            ))
            self.assertTrue(any(
                "инициализация очереди публикаций" in item.value for item in app.error
            ))
            storage_button = next(
                item for item in app.button if item.label == "Проверить подключение"
            )
            storage_button.click().run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        storage_check.assert_called_once()
        self.assertTrue(any("Папка доступна · элементов: 16 (файлов в выборке: 16, папок: 0)." in item.value for item in app.success))
        self.assertTrue(any("ссылка загрузки: успешно" in item.value for item in app.caption))
        self.assertTrue(any("ссылка скачивания: успешно" in item.value for item in app.caption))
        self.assertTrue(any("PUT не выполнялась" in item.value for item in app.info))

    def test_schedule_controls_appear_immediately_when_mode_changes(self):
        from streamlit.testing.v1 import AppTest

        interactive_script = self.root / "interactive_schedule_app.py"
        interactive_script.write_text(
            "from pathlib import Path\n"
            "import pandas as pd\n"
            "from media_library import ensure_media_schema\n"
            "from publishing.integrated_ui import render_publications_ui\n"
            f"root = Path({str(self.root)!r})\n"
            "main_db = root / 'main.sqlite3'\n"
            "ensure_media_schema(main_db, root)\n"
            "render_publications_ui(root, main_db, pd.DataFrame())\n",
            encoding="utf-8",
        )
        app = AppTest.from_file(str(interactive_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertFalse(any(item.label == "Дата публикации" for item in app.date_input))
        self.assertFalse(any(item.label == "Время публикации" for item in app.time_input))

        next(item for item in app.radio if item.label == "Режим").set_value("Запланировать")
        app.run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertTrue(any(item.label == "Дата публикации" for item in app.date_input))
        self.assertTrue(any(item.label == "Время публикации" for item in app.time_input))

    def test_bulk_submit_button_immediately_publishes_planned_vk_and_telegram(self):
        from streamlit.testing.v1 import AppTest
        from publishing.store import create_jobs, initialize

        initialize(self.db_path)
        scheduled_at = "2026-12-20T08:00:00+00:00"
        vk_ids = create_jobs(
            self.db_path, platforms=["vk"], title="Bulk VK",
            caption="VK caption", status="planned", scheduled_at_utc=scheduled_at,
        )
        telegram_ids = create_jobs(
            self.db_path, platforms=["telegram"], title="Bulk Telegram",
            caption="Telegram caption", status="planned", scheduled_at_utc=scheduled_at,
        )
        app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])

        for job_id in (vk_ids[0], telegram_ids[0]):
            selection = next(
                item for item in app.checkbox
                if item.key == f"bulk_select_job_{job_id}"
            )
            selection.set_value(True)
        app.run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])

        bulk_button = next(
            item for item in app.button
            if item.label == "📤 Отправить все выбранные (2)"
        )
        with (
            patch("publishing.integrated_ui.publish_vk_community_post", return_value={
                "group_id": "456", "post_id": 987, "url": "https://vk.com/wall-456_987",
            }) as vk_send,
            patch("publishing.integrated_ui.is_telegram_configured", return_value=True),
            patch("publishing.integrated_ui.publish_telegram_job", return_value={
                "message_id": 654, "chat_id": -100123,
            }) as telegram_send,
        ):
            bulk_button.click().run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        vk_send.assert_called_once()
        telegram_send.assert_called_once()
        self.assertTrue(any("VK подтвердил публикацию №987" in item.value for item in app.success))
        self.assertTrue(any("Telegram подтвердил отправку" in item.value for item in app.success))

    def test_ui_renders_manual_vk_mode_and_schedule_controls(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertTrue(any("немедленная отправка выбранных заданий" in item.value for item in app.caption))
        self.assertTrue(any("Публикации и Рассылка" in item.value for item in app.subheader))

        self.assertEqual(
            next(item for item in app.radio if item.label == "Режим").value,
            "Запланировать",
        )
        self.assertTrue(any(item.label == "Дата публикации" for item in app.date_input))
        self.assertTrue(any(item.label == "Время публикации" for item in app.time_input))
        self.assertTrue(self.db_path.is_file())
        self.assertTrue(self.media_dir.parent.is_dir())


    def test_metricool_live_analytics_tool_arguments_match_current_schema(self):
        from datetime import date
        from types import SimpleNamespace
        from publishing.integrated_ui import _metricool_readonly_arguments

        brand = {"id": 8575783, "timezone": "Europe/Moscow"}
        available_metrics_tool = SimpleNamespace(input_schema={
            "properties": {
                "network": {"type": "string", "enum": ["googleBusinessProfile", "facebook"]},
            },
            "required": [],
        })
        available_args = _metricool_readonly_arguments(
            available_metrics_tool, brand=brand, network="gmb",
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        self.assertEqual(available_args, {"network": "googleBusinessProfile"})

        analytics_tool = SimpleNamespace(input_schema={
            "properties": {
                "brandId": {"type": "string"},
                "metrics": {"type": "array", "items": {"type": "string"}},
                "from": {"type": "string"},
                "to": {"type": "string"},
            },
            "required": ["brandId", "metrics", "from", "to"],
        })
        analytics_args = _metricool_readonly_arguments(
            analytics_tool, brand=brand, network="gmb",
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            metrics=["GMEV12", "GMPO10"], timezone_name="Europe/Moscow",
        )
        self.assertEqual(analytics_args["brandId"], "8575783")
        self.assertEqual(analytics_args["metrics"], ["GMEV12", "GMPO10"])
        self.assertEqual(analytics_args["from"], "2026-12-01T00:00:00+03:00")
        self.assertEqual(analytics_args["to"], "2026-12-07T23:59:59+03:00")

    def test_metricool_metric_catalog_uses_field_ids_and_skips_deprecated_metrics(self):
        from publishing.integrated_ui import _metricool_metric_choices

        payload = [
            {"fieldId": "GMEV12", "metricLabel": "GBP Evolution > Reviews Rating", "description": "Average rating"},
            {"fieldId": "GMEV13", "metricLabel": "GBP Evolution > Reviews Count", "description": "Number of reviews"},
            {"fieldId": "GMEV01", "metricLabel": "Deprecated: old metric", "description": "Do not use"},
        ]
        choices = _metricool_metric_choices(payload)
        self.assertEqual(
            choices,
            {
                "GBP Evolution > Reviews Rating · GMEV12": "GMEV12",
                "GBP Evolution > Reviews Count · GMEV13": "GMEV13",
            },
        )

    def test_fast_bulk_selector_applies_multiple_jobs_and_shows_top_send_button(self):
        from streamlit.testing.v1 import AppTest
        from publishing.store import create_jobs, initialize

        initialize(self.db_path)
        job_ids = create_jobs(
            self.db_path,
            platforms=["telegram", "google_business_profile"],
            title="Fast batch draft",
            caption="Batch caption",
            status="draft",
        )
        app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])

        # Form widgets do not submit their edited values on a plain rerun.
        # Set the multiselect and submit its form in the same AppTest cycle.
        app.multiselect(key="publishing_fast_bulk_selection_ids").set_value(job_ids)
        next(
            item for item in app.button
            if item.label == "Применить быстрый выбор"
        ).click().run()

        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertEqual(
            [
                job_id for job_id in job_ids
                if app.session_state.get(f"bulk_select_job_{job_id}", False)
            ],
            job_ids,
        )
        self.assertTrue(any(
            item.label == f"📤 Запустить выбранные задания ({len(job_ids)})"
            for item in app.button
        ))

    def test_metricool_client_is_reused_between_streamlit_reruns(self):
        from publishing.integrated_ui import _cached_metricool_client

        state = {}
        with patch("publishing.integrated_ui.st.session_state", state):
            first = _cached_metricool_client("session-token")
            second = _cached_metricool_client("session-token")
            refreshed = _cached_metricool_client("new-session-token")

        self.assertIs(first, second)
        self.assertIsNot(first, refreshed)
        self.assertEqual(refreshed.access_token, "new-session-token")

    def test_metricool_brand_lookup_is_cached_and_can_be_refreshed(self):
        from publishing.integrated_ui import _metricool_brands_for_publishing

        class FakeClient:
            calls = 0

            def get_brands(self):
                self.calls += 1
                return {"brands": [{"id": self.calls}]}

            @staticmethod
            def parse_brands(result):
                return result["brands"]

        state = {}
        client = FakeClient()
        with patch("publishing.integrated_ui.st.session_state", state):
            first = _metricool_brands_for_publishing(client)
            second = _metricool_brands_for_publishing(client)
            refreshed = _metricool_brands_for_publishing(client, force_refresh=True)

        self.assertEqual(client.calls, 2)
        self.assertEqual(first, second)
        self.assertNotEqual(first, refreshed)

if __name__ == "__main__":
    unittest.main()
