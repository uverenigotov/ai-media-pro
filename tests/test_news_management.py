from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from serp_monitor.news_management import _update_rss, _update_sitemap, SLUG_RE
from serp_monitor.seo_editorial import NEWS_URL


def test_news_slug_validation_is_restricted_to_safe_ascii_paths():
    assert SLUG_RE.fullmatch("primer-novosti-2026")
    assert not SLUG_RE.fullmatch("../index")
    assert not SLUG_RE.fullmatch("novost.html")
    assert not SLUG_RE.fullmatch("новость")


def test_update_rss_changes_only_matching_item():
    url = NEWS_URL + "primer.html"
    source = (
        '<rss version="2.0"><channel><title>News</title>'
        f'<item><title>Old</title><link>{url}</link><description>Old text</description></item>'
        '<item><title>Other</title><link>https://example.com/other.html</link></item>'
        '</channel></rss>'
    )
    result = ET.fromstring(_update_rss(source, "primer", "New title", "New excerpt"))
    items = result.find("channel").findall("item")
    assert items[0].findtext("title") == "New title"
    assert items[0].findtext("description") == "New excerpt"
    assert items[1].findtext("title") == "Other"


def test_update_rss_refuses_missing_or_duplicate_news():
    source = '<rss version="2.0"><channel><title>News</title></channel></rss>'
    with pytest.raises(ValueError):
        _update_rss(source, "missing", "Title", "Excerpt")


def test_update_sitemap_updates_existing_entry_without_adding_duplicate():
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    url = NEWS_URL + "primer.html"
    source = (
        f'<urlset xmlns="{ns}"><url><loc>{url}</loc><lastmod>2026-01-01</lastmod></url>'
        '</urlset>'
    )
    result = ET.fromstring(_update_sitemap(source, "primer"))
    entries = result.findall(f"{{{ns}}}url")
    assert len(entries) == 1
    assert entries[0].findtext(f"{{{ns}}}loc") == url
    assert entries[0].findtext(f"{{{ns}}}lastmod")


def test_update_sitemap_refuses_missing_entry():
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    source = f'<urlset xmlns="{ns}"></urlset>'
    with pytest.raises(ValueError):
        _update_sitemap(source, "missing")
