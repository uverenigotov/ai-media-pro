"""Manual CRUD for already published ArmavirteleRemont news. No scheduling or publishing queue."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import urllib.error
import urllib.request
from datetime import date
from typing import Any, Mapping

from .seo_editorial import (
    BRANCH, REPOSITORY, NEWS_URL, _parse_feed, _atomic_commit, _verify_public_article,
)
from .seo_change_workflow import read_github_page_file

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _target(path: str) -> dict[str, str]:
    owner, repo = REPOSITORY.split("/", 1)
    return {"owner": owner, "repo": repo, "path": path, "branch": BRANCH}


def _read(path: str, token: str) -> str:
    return read_github_page_file(_target(path), token=token)[0]


def _feed(token: str) -> list[dict[str, Any]]:
    return _parse_feed(_read("news/feed.json", token))


def list_news(token: str) -> dict[str, Any]:
    items = _feed(token)
    return {"status": "ok", "items": items}


def read_news(token: str, slug: str) -> dict[str, Any]:
    slug = str(slug or "").strip()
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("Некорректный адрес новости.")
    items = _feed(token)
    item = next((x for x in items if str(x.get("url") or "") == slug + ".html"), None)
    if item is None:
        raise ValueError("Новость отсутствует в news/feed.json.")
    source = _read("news/" + slug + ".html", token)
    return {"status": "ok", "item": item, "html": source, "slug": slug}


def _text(root: ET.Element, tag: str, value: str) -> None:
    node = root.find(tag)
    if node is None:
        node = ET.SubElement(root, tag)
    node.text = value


def _update_rss(source: str, slug: str, title: str, excerpt: str) -> str:
    root = ET.fromstring(source)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("В news/rss.xml отсутствует channel.")
    url = NEWS_URL + slug + ".html"
    matches = [node for node in channel.findall("item") if node.findtext("link", default="") == url]
    if len(matches) != 1:
        raise ValueError("RSS не содержит ровно одну запись этой новости; сохранение остановлено.")
    _text(matches[0], "title", title)
    _text(matches[0], "description", excerpt)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _update_sitemap(source: str, slug: str) -> str:
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", ns)
    root = ET.fromstring(source)
    url = NEWS_URL + slug + ".html"
    matches = [node for node in list(root) if node.findtext(f"{{{ns}}}loc", default="") == url]
    if len(matches) != 1:
        raise ValueError("В sitemap.xml не найдена ровно одна запись этой новости.")
    lastmod = matches[0].find(f"{{{ns}}}lastmod")
    if lastmod is None:
        lastmod = ET.SubElement(matches[0], f"{{{ns}}}lastmod")
    lastmod.text = date.today().isoformat()
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def save_news(token: str, slug: str, html: str, title: str, seo_title: str, excerpt: str) -> dict[str, Any]:
    slug = str(slug or "").strip()
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("Некорректный адрес новости.")
    if not isinstance(html, str) or "<html" not in html.lower() or "</html>" not in html.lower():
        raise ValueError("HTML статьи не прошёл базовую проверку.")
    if not title.strip() or len(title.strip()) > 180:
        raise ValueError("Укажите заголовок длиной до 180 символов.")
    if not seo_title.strip() or len(seo_title.strip()) > 70:
        raise ValueError("SEO Title должен содержать от 1 до 70 символов.")
    if not excerpt.strip() or len(excerpt.strip()) > 300:
        raise ValueError("Краткое описание должно содержать от 1 до 300 символов.")
    if re.search(r"<title\b[^>]*>.*?</title\s*>", html, re.I | re.S) is None:
        raise ValueError("В HTML не найден тег <title>.")
    import html as html_lib
    found_title = re.search(r"<title\b[^>]*>(.*?)</title\s*>", html, re.I | re.S)
    if " ".join(html_lib.unescape(re.sub(r"<[^>]*>", " ", found_title.group(1))).split()) != seo_title.strip():
        raise ValueError("SEO Title в поле и в HTML должны совпадать.")
    items = _feed(token)
    index = next((i for i, x in enumerate(items) if str(x.get("url") or "") == slug + ".html"), None)
    if index is None:
        raise ValueError("Можно редактировать только уже опубликованные новости.")
    old_html = _read("news/" + slug + ".html", token)
    feed_source = _read("news/feed.json", token)
    rss_source = _read("news/rss.xml", token)
    sitemap_source = _read("sitemap.xml", token)
    if not old_html or not feed_source:
        raise RuntimeError("Не удалось получить исходные файлы сайта.")
    item = dict(items[index])
    item.update({"title": title.strip(), "seo_title": seo_title.strip(), "excerpt": excerpt.strip()})
    items[index] = item
    feed_after = json.dumps(items, ensure_ascii=False, indent=2) + "\n"
    files = {
        "news/" + slug + ".html": html,
        "news/feed.json": feed_after,
        "news/rss.xml": _update_rss(rss_source, slug, title.strip(), excerpt.strip()),
        "sitemap.xml": _update_sitemap(sitemap_source, slug),
    }
    # Optimistic concurrency check: never overwrite a change made after the preview was loaded.
    for path, original in (
        ("news/" + slug + ".html", old_html),
        ("news/feed.json", feed_source),
        ("news/rss.xml", rss_source),
        ("sitemap.xml", sitemap_source),
    ):
        if _read(path, token) != original:
            return {"status": "conflict", "path": path}
    commit_sha = _atomic_commit(
        owner=REPOSITORY.split("/", 1)[0], repo=REPOSITORY.split("/", 1)[1],
        branch=BRANCH, token=token, files=files, message="News: update " + slug,
    )
    repository_verified = all(_read(path, token) == value for path, value in files.items())
    public_verified = _verify_public_article(NEWS_URL + slug + ".html", seo_title.strip())
    verified = repository_verified and public_verified
    return {
        "status": "saved" if verified else "verification_pending",
        "commit_sha": commit_sha, "verified": verified,
        "repository_verified": repository_verified, "public_verified": public_verified,
    }


def delete_news(token: str, slug: str) -> dict[str, Any]:
    slug = str(slug or "").strip()
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("Некорректный адрес новости.")
    items = _feed(token)
    filtered = [x for x in items if str(x.get("url") or "") != slug + ".html"]
    if len(filtered) == len(items):
        raise ValueError("Новость не найдена в ленте.")
    article_path = "news/" + slug + ".html"
    article_source = _read(article_path, token)
    feed_source = _read("news/feed.json", token)
    rss_source = _read("news/rss.xml", token)
    sitemap_source = _read("sitemap.xml", token)
    rss_root = ET.fromstring(rss_source)
    channel = rss_root.find("channel")
    if channel is None:
        raise ValueError("В RSS отсутствует channel.")
    url = NEWS_URL + slug + ".html"
    rss_matches = [node for node in channel.findall("item") if node.findtext("link", default="") == url]
    if len(rss_matches) != 1:
        raise ValueError("RSS не содержит ровно одну запись этой новости.")
    channel.remove(rss_matches[0])
    rss_after = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss_root, encoding="unicode") + "\n"
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", ns)
    sitemap_root = ET.fromstring(sitemap_source)
    sitemap_matches = [node for node in list(sitemap_root) if node.findtext(f"{{{ns}}}loc", default="") == url]
    if len(sitemap_matches) != 1:
        raise ValueError("В sitemap.xml не найдена ровно одна запись этой новости.")
    sitemap_root.remove(sitemap_matches[0])
    sitemap_after = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(sitemap_root, encoding="unicode") + "\n"
    files = {
        "news/feed.json": json.dumps(filtered, ensure_ascii=False, indent=2) + "\n",
        "news/rss.xml": rss_after,
        "sitemap.xml": sitemap_after,
    }
    for path, original in (
        (article_path, article_source), ("news/feed.json", feed_source),
        ("news/rss.xml", rss_source), ("sitemap.xml", sitemap_source),
    ):
        if _read(path, token) != original:
            return {"status": "conflict", "path": path}
    commit_sha = _atomic_commit(
        owner=REPOSITORY.split("/", 1)[0], repo=REPOSITORY.split("/", 1)[1],
        branch=BRANCH, token=token, files=files, message="News: delete " + slug,
        delete_paths=[article_path],
    )
    repository_verified = all(_read(path, token) == value for path, value in files.items())
    article_missing_publicly = False
    try:
        request = urllib.request.Request(NEWS_URL + slug + ".html", headers={"User-Agent": "AI-MEDIA-PRO-Zmeelov-News/1.0"})
        with urllib.request.urlopen(request, timeout=12):
            article_missing_publicly = False
    except urllib.error.HTTPError as exc:
        article_missing_publicly = exc.code == 404
    except (urllib.error.URLError, TimeoutError, OSError):
        article_missing_publicly = False
    verified = repository_verified and article_missing_publicly
    return {
        "status": "deleted" if verified else "verification_pending",
        "commit_sha": commit_sha, "verified": verified,
        "repository_verified": repository_verified,
        "public_article_missing": article_missing_publicly,
    }
