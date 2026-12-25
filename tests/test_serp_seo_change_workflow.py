from __future__ import annotations

import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from serp_monitor.seo_change_workflow import (
    build_html_preview,
    get_automated_site_id,
    github_pages_target,
    ensure_seo_change_schema,
    create_change_proposal,
    get_change_proposal,
    approve_and_apply_change,
)


class SeoChangeWorkflowTests(unittest.TestCase):
    def test_github_pages_project_url_maps_to_repository_file(self):
        target = github_pages_target(
            "https://armavirteleremont.github.io/remontledtv/",
            "https://armavirteleremont.github.io/remontledtv/news/example.html",
        )
        self.assertEqual(target, {
            "owner": "armavirteleremont",
            "repo": "remontledtv",
            "path": "news/example.html",
            "branch": "main",
        })

    def test_github_pages_homepage_maps_to_index_html(self):
        target = github_pages_target(
            "https://armavirteleremont.github.io/remontledtv/",
            "https://armavirteleremont.github.io/remontledtv/",
        )
        self.assertEqual(target["path"], "index.html")

    def test_preview_changes_only_approved_seo_fields_and_preserves_other_markup(self):
        source = """<!doctype html>
<html lang="ru">
<head>
<title>Старый заголовок</title>
<meta name="description" content="Старое описание">
<script>window.analyticsReady = true;</script>
</head>
<body><main><h1>Старый H1</h1><p>Текст страницы</p></main></body>
</html>"""
        result = build_html_preview(source, [
            {"field": "Title", "before": "Старый заголовок", "after": "Новый заголовок"},
            {"field": "Meta description", "before": "Старое описание", "after": "Новое описание"},
            {"field": "H1", "before": "Старый H1", "after": "Новый H1"},
        ])
        self.assertIn("<title>Новый заголовок</title>", result)
        self.assertIn('content="Новое описание"', result)
        self.assertIn("<h1>Новый H1</h1>", result)
        self.assertIn("window.analyticsReady = true;", result)
        self.assertIn("<p>Текст страницы</p>", result)

    def test_preview_refuses_stale_source_instead_of_overwriting_it(self):
        source = "<html><head><title>Актуальный заголовок</title></head><body></body></html>"
        with self.assertRaisesRegex(ValueError, "отличается от отчёта"):
            build_html_preview(source, [
                {"field": "Title", "before": "Старый заголовок", "after": "Новый заголовок"},
            ])

    def test_preview_refuses_automatic_h1_change_when_page_has_multiple_h1(self):
        source = "<html><head><title>Title</title></head><body><h1>Первый</h1><h1>Второй</h1></body></html>"
        with self.assertRaisesRegex(ValueError, "ровно один H1"):
            build_html_preview(source, [
                {"field": "H1", "before": "Первый | Второй", "after": "Новый"},
            ])

    def test_preview_proposal_is_persisted_and_complex_h1_is_left_manual(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "zmeelov.sqlite"
            site = {
                "site_id": 11, "business_id": 1,
                "business_slug": "armavirtele-remont",
                "url": "https://armavirteleremont.github.io/remontledtv/",
                "is_primary": True,
            }
            source = """<html><head><title>Старый Title</title>
<meta name="description" content="Старое описание"></head>
<body><h1>Первый H1</h1><h1>Второй H1</h1></body></html>"""
            brief = {
                "page_url": "https://armavirteleremont.github.io/remontledtv/",
                "keyword": "ремонт телевизоров Армавир",
                "changes": [
                    {"field": "Title", "before": "Старый Title", "after": "Новый Title"},
                    {"field": "Meta description", "before": "Старое описание", "after": "Новое описание"},
                    {"field": "H1", "before": "Первый H1 | Второй H1", "after": "Новый H1"},
                ],
            }
            with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(source, "blob-sha")):
                preview = create_change_proposal(db_path, site=site, brief=brief)
            saved = get_change_proposal(db_path, preview["proposal_id"])
            self.assertEqual(saved["state"], "previewed")
            self.assertIn("<title>Новый Title</title>", saved["after_html"])
            self.assertIn('content="Новое описание"', saved["after_html"])
            self.assertIn("<h1>Первый H1</h1>", saved["after_html"])
            self.assertEqual(len(preview["manual_changes"]), 1)
            self.assertEqual(preview["manual_changes"][0]["field"], "H1")

    def test_approval_requires_exact_phrase_before_any_github_write(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "zmeelov.sqlite"
            site = {
                "site_id": 11, "business_id": 1,
                "business_slug": "armavirtele-remont",
                "url": "https://armavirteleremont.github.io/remontledtv/",
                "is_primary": True,
            }
            source = "<html><head><title>Old</title></head><body></body></html>"
            brief = {
                "page_url": "https://armavirteleremont.github.io/remontledtv/",
                "changes": [{"field": "Title", "before": "Old", "after": "New"}],
            }
            with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(source, "blob-sha")):
                preview = create_change_proposal(db_path, site=site, brief=brief)
            with patch("serp_monitor.seo_change_workflow._github_request") as github_write:
                with self.assertRaisesRegex(ValueError, "точную фразу"):
                    approve_and_apply_change(
                        db_path, preview["proposal_id"], token="test-token", confirmation="ДА",
                    )
                github_write.assert_not_called()

    def test_stale_github_file_blocks_approved_write(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "zmeelov.sqlite"
            site = {
                "site_id": 11, "business_id": 1,
                "business_slug": "armavirtele-remont",
                "url": "https://armavirteleremont.github.io/remontledtv/",
                "is_primary": True,
            }
            source = "<html><head><title>Old</title></head><body></body></html>"
            brief = {
                "page_url": "https://armavirteleremont.github.io/remontledtv/",
                "changes": [{"field": "Title", "before": "Old", "after": "New"}],
            }
            with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(source, "blob-sha")):
                preview = create_change_proposal(db_path, site=site, brief=brief)
            with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(source + " ", "new-blob-sha")):
                with self.assertRaisesRegex(RuntimeError, "изменился после предпросмотра"):
                    approve_and_apply_change(
                        db_path, preview["proposal_id"], token="test-token", confirmation="ВНОСИТЬ",
                    )
            self.assertEqual(get_change_proposal(db_path, preview["proposal_id"])["state"], "previewed")

    def test_automation_target_is_seeded_only_from_primary_armavir_site(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "zmeelov.sqlite"
            ensure_seo_change_schema(db_path)
            sites = [
                {
                    "site_id": 11, "business_slug": "armavirtele-remont",
                    "url": "https://armavirteleremont.github.io/remontledtv/",
                    "is_primary": True,
                },
                {
                    "site_id": 12, "business_slug": "armavirtele-remont",
                    "url": "https://remontledtv.clients.site/",
                    "is_primary": False,
                },
            ]
            self.assertEqual(get_automated_site_id(db_path, sites), 11)
            with sqlite3.connect(db_path) as conn:
                row = conn.execute(
                    "SELECT setting_value FROM serp_seo_change_settings WHERE setting_key='automated_site_id'"
                ).fetchone()
            self.assertEqual(row, ("11",))


if __name__ == "__main__":
    unittest.main()
