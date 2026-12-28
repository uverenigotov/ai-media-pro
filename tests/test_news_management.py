from __future__ import annotations

"""Regression tests for safe manual news editing, creation and image uploads."""

import unittest
import xml.etree.ElementTree as ET

from serp_monitor.news_management import _update_rss, _update_sitemap, SLUG_RE, create_news, upload_news_image
from serp_monitor.seo_editorial import NEWS_URL


class NewsManagementTests(unittest.TestCase):
    def test_news_slug_validation_is_restricted_to_safe_ascii_paths(self):
        self.assertTrue(SLUG_RE.fullmatch("primer-novosti-2026"))
        self.assertFalse(SLUG_RE.fullmatch("../index"))
        self.assertFalse(SLUG_RE.fullmatch("novost.html"))
        self.assertFalse(SLUG_RE.fullmatch("новость"))

    def test_update_rss_changes_only_matching_item(self):
        url = NEWS_URL + "primer.html"
        source = (
            '<rss version="2.0"><channel><title>News</title>'
            f'<item><title>Old</title><link>{url}</link><description>Old text</description></item>'
            '<item><title>Other</title><link>https://example.com/other.html</link></item>'
            '</channel></rss>'
        )
        result = ET.fromstring(_update_rss(source, "primer", "New title", "New excerpt"))
        items = result.find("channel").findall("item")
        self.assertEqual(items[0].findtext("title"), "New title")
        self.assertEqual(items[0].findtext("description"), "New excerpt")
        self.assertEqual(items[1].findtext("title"), "Other")

    def test_update_rss_refuses_missing_news(self):
        source = '<rss version="2.0"><channel><title>News</title></channel></rss>'
        with self.assertRaises(ValueError):
            _update_rss(source, "missing", "Title", "Excerpt")

    def test_update_sitemap_updates_existing_entry_without_adding_duplicate(self):
        ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
        url = NEWS_URL + "primer.html"
        source = (
            f'<urlset xmlns="{ns}"><url><loc>{url}</loc><lastmod>2026-01-01</lastmod></url>'
            '</urlset>'
        )
        result = ET.fromstring(_update_sitemap(source, "primer"))
        entries = result.findall(f"{{{ns}}}url")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].findtext(f"{{{ns}}}loc"), url)
        self.assertTrue(entries[0].findtext(f"{{{ns}}}lastmod"))

    def test_update_sitemap_refuses_missing_entry(self):
        ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
        source = f'<urlset xmlns="{ns}"></urlset>'
        with self.assertRaises(ValueError):
            _update_sitemap(source, "missing")


    def test_create_news_rejects_incomplete_article_before_github_write(self):
        with self.assertRaises(ValueError):
            create_news("unused", {"title": "", "slug": "../bad", "description": "", "body": ""})

    def test_image_upload_rejects_unsafe_slug_and_unsupported_extension(self):
        with self.assertRaises(ValueError):
            upload_news_image("unused", "../bad", "photo.png", "bm90YW4=")
        with self.assertRaises(ValueError):
            upload_news_image("unused", "valid-slug", "photo.svg", "bm90YW4=")

    def test_image_upload_checks_file_signature(self):
        with self.assertRaises(ValueError):
            upload_news_image("unused", "valid-slug", "photo.png", "bm90YW4=")


if __name__ == "__main__":
    unittest.main()
