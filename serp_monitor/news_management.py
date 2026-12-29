"""Manual CRUD for already published ArmavirteleRemont news. No scheduling or publishing queue."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import urllib.error
import urllib.request
from datetime import date
import base64
import mimetypes
import secrets
from typing import Any, Mapping

from .seo_editorial import (
    BRANCH, REPOSITORY, NEWS_URL, _parse_feed, _atomic_commit, _verify_public_article,
    _verify_public_image, _verify_github_binary_file, _build_feed, _build_rss,
    _build_sitemap, _normalize_custom_article, render_article_html, _seo_title,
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


MAX_NEWS_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_SIGNATURES = {
    ".jpg": (b"\\xff\\xd8\\xff",),
    ".jpeg": (b"\\xff\\xd8\\xff",),
    ".png": (b"\\x89PNG\\r\\n\\x1a\\n",),
    ".webp": (b"RIFF",),
}


def create_news(token: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Create and publish one new article only after an explicit UI confirmation."""
    article = _normalize_custom_article(payload)
    title = str(article["title"]).strip()
    description = str(article["description"]).strip()
    if len(title) > 140 or len(description) > 300:
        raise ValueError("Заголовок или SEO-описание превышают допустимую длину.")
    sections = payload.get("sections")
    if isinstance(sections, list) and sections:
        normalized_sections = []
        for section in sections[:12]:
            if not isinstance(section, Mapping):
                continue
            heading = " ".join(str(section.get("heading") or "").split())
            paragraphs = [
                " ".join(str(value).split())
                for value in (section.get("paragraphs") or [])
                if str(value).strip()
            ]
            if heading and paragraphs:
                normalized_sections.append((heading[:120], paragraphs[:8]))
        if normalized_sections:
            article["sections"] = normalized_sections
    article["lead"] = " ".join(str(payload.get("lead") or article.get("lead") or "").split())
    article["note"] = " ".join(str(payload.get("note") or article.get("note") or "").split())
    if len(article["lead"]) < 80 or len(article["lead"]) > 1200:
        raise ValueError("Вступление должно содержать от 80 до 1200 символов.")
    if not article["sections"] or len(article["sections"]) < 2:
        raise ValueError("Добавьте не менее двух содержательных разделов.")
    for heading, paragraphs in article["sections"]:
        if len(heading) > 120 or not paragraphs or any(len(p) < 30 or len(p) > 1600 for p in paragraphs):
            raise ValueError("Проверьте заголовки и абзацы разделов статьи.")
    slug = str(article["slug"])
    items = _feed(token)
    if any(str(item.get("url") or "") == slug + ".html" for item in items):
        raise ValueError("Статья с таким URL уже существует. Выберите другой адрес.")
    image_url = str(payload.get("image_url") or "").strip()
    inline_image_urls = [
        str(value).strip() for value in (payload.get("inline_image_urls") or [])
        if str(value).strip()
    ][:8]
    allowed_prefix = NEWS_URL + "images/"
    if any(not value.startswith(allowed_prefix) for value in ([image_url] if image_url else []) + inline_image_urls):
        raise ValueError("Изображения должны быть загружены в медиатеку новостей сайта.")
    published = date.today()
    html = render_article_html(
        article, published, image_url=image_url, inline_image_urls=inline_image_urls
    )
    feed_source = _read("news/feed.json", token)
    rss_source = _read("news/rss.xml", token)
    sitemap_source = _read("sitemap.xml", token)
    files = {
        "news/" + slug + ".html": html,
        "news/feed.json": _build_feed(items, article, published, image_url=image_url),
        "news/rss.xml": _build_rss(rss_source, article, published),
        "sitemap.xml": _build_sitemap(sitemap_source, article, published),
    }
    for path, original in (
        ("news/feed.json", feed_source), ("news/rss.xml", rss_source),
        ("sitemap.xml", sitemap_source),
    ):
        if _read(path, token) != original:
            return {"status": "conflict", "path": path}
    commit_sha = _atomic_commit(
        owner=REPOSITORY.split("/", 1)[0], repo=REPOSITORY.split("/", 1)[1],
        branch=BRANCH, token=token, files=files, message="News: publish " + slug,
    )
    repository_verified = all(_read(path, token) == value for path, value in files.items())
    public_verified = _verify_public_article(NEWS_URL + slug + ".html", _seo_title(article), image_url)
    verified = repository_verified and public_verified
    return {
        "status": "created" if verified else "verification_pending",
        "slug": slug, "url": NEWS_URL + slug + ".html", "commit_sha": commit_sha,
        "repository_verified": repository_verified, "public_verified": public_verified,
    }


def upload_news_image(token: str, slug: str, filename: str, encoded_data: str) -> dict[str, Any]:
    """Upload a validated image into the news image folder without deleting existing assets."""
    if not SLUG_RE.fullmatch(str(slug or "")):
        raise ValueError("Сначала укажите корректный URL новой статьи.")
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(filename or "").strip()).strip(".-")
    extension = "." + safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if extension not in _IMAGE_SIGNATURES:
        raise ValueError("Поддерживаются только JPG, PNG и WebP.")
    try:
        data = base64.b64decode(str(encoded_data or ""), validate=True)
    except Exception as exc:
        raise ValueError("Не удалось прочитать файл изображения.") from exc
    if not data or len(data) > MAX_NEWS_IMAGE_BYTES:
        raise ValueError("Размер изображения должен быть не более 5 МБ.")
    signatures = _IMAGE_SIGNATURES[extension]
    if not any(data.startswith(signature) for signature in signatures):
        if extension == ".webp" and not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
            raise ValueError("Содержимое файла не соответствует формату WebP.")
        elif extension != ".webp":
            raise ValueError("Содержимое файла не соответствует расширению.")
    if extension == ".webp" and data[8:12] != b"WEBP":
        raise ValueError("Файл не является корректным WebP.")
    suffix = secrets.token_hex(4)
    path = f"news/images/{slug}-{suffix}{extension}"
    owner, repo = REPOSITORY.split("/", 1)
    commit_sha = _atomic_commit(
        owner=owner, repo=repo, branch=BRANCH, token=token,
        files={}, binary_files={path: data},
        message="News: add image for " + slug,
    )
    url = NEWS_URL + "images/" + path.rsplit("/", 1)[-1]
    verified = _verify_github_binary_file(
        owner=owner, repo=repo, branch=BRANCH, path=path, token=token, expected=data
    ) and _verify_public_image(url)
    return {
        "status": "uploaded" if verified else "verification_pending",
        "url": url, "path": path, "commit_sha": commit_sha, "verified": verified,
        "content_type": mimetypes.guess_type(safe_name)[0] or "application/octet-stream",
    }
