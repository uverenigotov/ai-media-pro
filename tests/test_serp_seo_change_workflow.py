from __future__ import annotations

import sqlite3

import pytest

from serp_monitor.seo_change_workflow import (
    build_html_preview,
    get_automated_site_id,
    github_pages_target,
    ensure_seo_change_schema,
)


def test_github_pages_project_url_maps_to_repository_file():
    target = github_pages_target(
        "https://armavirteleremont.github.io/remontledtv/",
        "https://armavirteleremont.github.io/remontledtv/news/example.html",
    )
    assert target == {
        "owner": "armavirteleremont",
        "repo": "remontledtv",
        "path": "news/example.html",
        "branch": "main",
    }


def test_github_pages_homepage_maps_to_index_html():
    target = github_pages_target(
        "https://armavirteleremont.github.io/remontledtv/",
        "https://armavirteleremont.github.io/remontledtv/",
    )
    assert target["path"] == "index.html"


def test_preview_changes_only_approved_seo_fields_and_preserves_other_markup():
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
    assert "<title>Новый заголовок</title>" in result
    assert 'content="Новое описание"' in result
    assert "<h1>Новый H1</h1>" in result
    assert "window.analyticsReady = true;" in result
    assert "<p>Текст страницы</p>" in result


def test_preview_refuses_stale_source_instead_of_overwriting_it():
    source = "<html><head><title>Актуальный заголовок</title></head><body></body></html>"
    with pytest.raises(ValueError, match="отличается от отчёта"):
        build_html_preview(source, [
            {"field": "Title", "before": "Старый заголовок", "after": "Новый заголовок"},
        ])


def test_preview_refuses_automatic_h1_change_when_page_has_multiple_h1():
    source = "<html><head><title>Title</title></head><body><h1>Первый</h1><h1>Второй</h1></body></html>"
    with pytest.raises(ValueError, match="ровно один H1"):
        build_html_preview(source, [
            {"field": "H1", "before": "Первый | Второй", "after": "Новый"},
        ])


def test_automation_target_is_seeded_only_from_primary_armavir_site(tmp_path):
    db_path = tmp_path / "zmeelov.sqlite"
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
    assert get_automated_site_id(db_path, sites) == 11
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT setting_value FROM serp_seo_change_settings WHERE setting_key='automated_site_id'"
        ).fetchone()
    assert row == ("11",)
