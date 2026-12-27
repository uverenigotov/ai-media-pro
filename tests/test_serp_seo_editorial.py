from datetime import date, datetime, timedelta, timezone
import json

from serp_monitor.seo_editorial import (
    ARTICLE_LIBRARY,
    _build_feed,
    _build_rss,
    _build_sitemap,
    _interval_days,
    _latest_publication,
    _seo_description,
    _seo_title,
    maybe_publish_due_article,
    render_article_html,
    _normalize_custom_article,
)


def test_editorial_publishing_is_disabled_without_explicit_opt_in():
    assert maybe_publish_due_article({}) == {
        "status": "disabled",
        "reason": "ZMELOV_AUTO_PUBLISH_NEWS is not enabled",
    }


def test_editorial_publishing_waits_for_dedicated_github_token():
    result = maybe_publish_due_article({"ZMELOV_AUTO_PUBLISH_NEWS": "true"})
    assert result["status"] == "paused_by_configuration"
    assert result["reason"] == "missing_ZMELOV_NEWS_GITHUB_TOKEN"


def test_editorial_interval_is_fixed_at_fourteen_days():
    assert _interval_days({}) == 14
    assert _interval_days({"ZMELOV_NEWS_INTERVAL_DAYS": "3"}) == 14
    assert _interval_days({"ZMELOV_NEWS_INTERVAL_DAYS": "30"}) == 14


def test_manual_publish_can_bypass_schedule_but_still_requires_repo_token():
    result = maybe_publish_due_article({}, force=True)
    assert result["status"] == "paused_by_configuration"
    assert result["reason"] == "missing_ZMELOV_NEWS_GITHUB_TOKEN"



def test_manual_publish_rejects_a_stale_or_mismatched_preview():
    from unittest.mock import patch

    feed = json.dumps([
        {
            "url": ARTICLE_LIBRARY[0]["slug"] + ".html",
            "date": "2026-12-27",
        }
    ])
    with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(feed, None)):
        result = maybe_publish_due_article(
            {"ZMELOV_NEWS_GITHUB_TOKEN": "repo-scoped-test-token"},
            force=True,
            expected_slug=ARTICLE_LIBRARY[0]["slug"],
        )
    assert result["status"] == "preview_changed"
    assert result["next_slug"] == ARTICLE_LIBRARY[1]["slug"]


def test_manual_publish_waits_when_latest_public_article_is_not_verified():
    from unittest.mock import patch

    feed = json.dumps([
        {
            "url": ARTICLE_LIBRARY[0]["slug"] + ".html",
            "seo_title": ARTICLE_LIBRARY[0]["title"],
            "date": "2026-12-27",
        }
    ])
    with (
        patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(feed, None)),
        patch("serp_monitor.seo_editorial._verify_public_article", return_value=False),
    ):
        result = maybe_publish_due_article(
            {"ZMELOV_NEWS_GITHUB_TOKEN": "repo-scoped-test-token"},
            force=True,
            expected_slug=ARTICLE_LIBRARY[1]["slug"],
        )
    assert result["status"] == "verification_pending"
    assert result["latest_public_article_verified"] is False

def test_article_html_has_unique_canonical_seo_metadata_and_article_schema():
    article = ARTICLE_LIBRARY[0]
    html = render_article_html(article, date(2026, 12, 28))
    assert f'<link rel="canonical" href="https://armavirteleremont.github.io/remontledtv/news/{article["slug"]}.html">' in html
    assert "<h1>" in html and html.count("<h1>") == 1
    assert 'name="description"' in html
    assert '"@type":"Article"' in html
    assert "datePublished" in html
    assert "главной странице Армавиртелеремонта" in html


def test_feed_rss_and_sitemap_are_updated_without_duplicate_items():
    article = ARTICLE_LIBRARY[0]
    published = date(2026, 12, 28)
    feed = _build_feed([], article, published)
    assert _latest_publication([{"date": published.isoformat()}]) == published
    assert article["slug"] + ".html" in feed
    assert json.loads(feed)[0]["seo_title"]

    rss = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Новости</title><link>https://example.test/news/</link>"
        "<description>Полезное</description></channel></rss>"
    )
    updated_rss = _build_rss(rss, article, published)
    assert article["title"] in updated_rss
    assert updated_rss.count(article["slug"] + ".html") == 2

    sitemap = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<url><loc>https://example.test/</loc></url></urlset>"
    )
    updated_sitemap = _build_sitemap(sitemap, article, published)
    assert article["slug"] + ".html" in updated_sitemap
    assert published.isoformat() in updated_sitemap


def test_due_check_uses_fourteen_days_from_last_publication():
    last = _latest_publication([{"date": "2026-12-24"}])
    assert last == date(2026, 12, 24)
    assert last is not None
    assert last + timedelta(days=14) == date(2027, 1, 7)



def test_seo_title_and_description_are_kept_within_snippet_lengths():
    article = ARTICLE_LIBRARY[-1]
    assert len(_seo_title(article)) <= 60
    assert len(_seo_description(article)) <= 160


def _custom_article_payload():
    return {
        "title": "Как правильно ухаживать за телевизором",
        "slug": "uhod-za-televizorom",
        "description": "Практические рекомендации по уходу за телевизором, чистке экрана и безопасной эксплуатации домашней техники.",
        "keyword": "уход за телевизором",
        "body": "Первый вводный абзац с полезным объяснением темы.\n\nВторой абзац с практическими рекомендациями и понятными действиями.",
    }


def test_custom_article_payload_is_normalized_and_validated():
    article = _normalize_custom_article(_custom_article_payload())
    assert article["slug"] == "uhod-za-televizorom"
    assert article["lead"].startswith("Первый вводный абзац")
    assert article["sections"][0][0] == "Материал"


def test_custom_article_rejects_non_latin_or_invalid_slug():
    payload = _custom_article_payload()
    payload["slug"] = "статья-кириллицей"
    try:
        _normalize_custom_article(payload)
    except ValueError as exc:
        assert "латинские" in str(exc)
    else:
        raise AssertionError("Invalid slug must be rejected")


def test_article_html_includes_cover_and_social_image_metadata():
    article = _normalize_custom_article(_custom_article_payload())
    image_url = "https://armavirteleremont.github.io/remontledtv/news/images/uhod-za-televizorom.jpg"
    inline_url = "https://armavirteleremont.github.io/remontledtv/news/images/uhod-za-televizorom-2.png"
    html = render_article_html(article, date(2026, 12, 28), image_url=image_url, inline_image_urls=[inline_url])
    assert f'<img src="{image_url}"' in html
    assert f'<meta property="og:image" content="{image_url}">' in html
    assert f'<meta name="twitter:image" content="{image_url}">' in html
    assert image_url in html
    assert inline_url in html
    assert '"image":["' + image_url in html


def test_custom_article_with_existing_feed_slug_is_rejected_as_duplicate():
    from unittest.mock import patch

    payload = _custom_article_payload()
    feed = json.dumps([
        {
            "url": payload["slug"] + ".html",
            "seo_title": payload["title"],
            "date": "2026-12-27",
        }
    ])
    with (
        patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=(feed, None)),
        patch("serp_monitor.seo_editorial._verify_public_article", return_value=True),
    ):
        result = maybe_publish_due_article(
            {"ZMELOV_NEWS_GITHUB_TOKEN": "repo-scoped-test-token"},
            force=True,
            expected_slug=payload["slug"],
            article_payload=payload,
        )
    assert result["status"] == "duplicate"



def test_custom_article_rejects_image_with_mismatched_file_signature():
    from unittest.mock import patch

    with patch("serp_monitor.seo_change_workflow.read_github_page_file", return_value=("[]", None)):
        result = maybe_publish_due_article(
            {"ZMELOV_NEWS_GITHUB_TOKEN": "repo-scoped-test-token"},
            force=True,
            expected_slug="uhod-za-televizorom",
            article_payload=_custom_article_payload(),
            image_bytes=b"not-a-jpeg-file",
            image_extension="jpg",
        )
    assert result["status"] == "invalid_image"



def test_news_feed_records_the_cover_image_url():
    article = _normalize_custom_article(_custom_article_payload())
    image_url = "https://armavirteleremont.github.io/remontledtv/news/images/uhod-za-televizorom.jpg"
    feed = json.loads(_build_feed([], article, date(2026, 12, 28), image_url=image_url))
    assert feed[0]["image"] == image_url
