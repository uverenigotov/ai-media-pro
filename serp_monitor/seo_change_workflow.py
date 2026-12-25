"""Approval-gated SEO change workflow for the Zmeelov specialist.

The first write adapter is intentionally limited to the registered primary
ArmavirteleRemont GitHub Pages site. Other registered sites remain advisory-only.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import difflib
import hashlib
import html
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


GITHUB_API = "https://api.github.com"
GITHUB_BRANCH = "main"
AUTOMATION_SETTING = "automated_site_id"
CONFIRMATION_PHRASE = "ВНОСИТЬ"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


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


def ensure_seo_change_schema(db_path: str | Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_seo_change_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS serp_seo_change_proposals (
                proposal_id TEXT PRIMARY KEY,
                business_id INTEGER NOT NULL,
                site_id INTEGER NOT NULL,
                site_url TEXT NOT NULL,
                page_url TEXT NOT NULL,
                keyword TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL,
                created_at TEXT NOT NULL,
                approved_at TEXT,
                applied_at TEXT,
                verified_at TEXT,
                github_owner TEXT NOT NULL,
                github_repo TEXT NOT NULL,
                github_path TEXT NOT NULL,
                github_branch TEXT NOT NULL,
                github_blob_sha TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                before_html TEXT NOT NULL,
                after_html TEXT NOT NULL,
                diff_text TEXT NOT NULL,
                changes_json TEXT NOT NULL,
                result_json TEXT NOT NULL DEFAULT '{}',
                error_text TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_serp_seo_proposals_site_date "
            "ON serp_seo_change_proposals(site_id, created_at DESC)"
        )


def get_automated_site_id(db_path: str | Path, sites: list[Mapping[str, Any]]) -> int | None:
    """Persist exactly one automation target, defaulting to the registered primary ArmavirteleRemont site."""
    ensure_seo_change_schema(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT setting_value FROM serp_seo_change_settings WHERE setting_key=?",
            (AUTOMATION_SETTING,),
        ).fetchone()
        if row:
            try:
                return int(row["setting_value"])
            except (TypeError, ValueError):
                return None

        candidates = [
            item for item in sites
            if bool(item.get("is_primary"))
            and _clean(item.get("business_slug")) == "armavirtele-remont"
            and "github.io/" in _clean(item.get("url")).lower()
        ]
        if len(candidates) != 1:
            return None
        site_id = int(candidates[0]["site_id"])
        conn.execute(
            "INSERT INTO serp_seo_change_settings(setting_key, setting_value, updated_at) VALUES (?, ?, ?)",
            (AUTOMATION_SETTING, str(site_id), _now()),
        )
        return site_id


def github_pages_target(site_url: str, page_url: str) -> dict[str, str]:
    """Resolve a GitHub Pages project URL to owner/repository/file without guessing a repo name."""
    site = urllib.parse.urlsplit(_clean(site_url))
    page = urllib.parse.urlsplit(_clean(page_url))
    if site.scheme != "https" or page.scheme != "https":
        raise ValueError("Автозапись поддерживается только для HTTPS GitHub Pages.")
    if not site.hostname or site.hostname != page.hostname or not site.hostname.endswith(".github.io"):
        raise ValueError("Страница должна находиться на том же домене GitHub Pages, что и зарегистрированный сайт.")
    site_parts = [urllib.parse.unquote(part) for part in site.path.split("/") if part]
    page_parts = [urllib.parse.unquote(part) for part in page.path.split("/") if part]
    if any(part in {".", ".."} or "/" in part or "\\" in part for part in site_parts + page_parts):
        raise ValueError("Путь страницы содержит недопустимый сегмент.")
    if not site_parts or not page_parts or page_parts[:len(site_parts)] != site_parts:
        raise ValueError("Не удалось однозначно определить репозиторий и путь страницы.")
    owner = site.hostname[:-len(".github.io")]
    repo = site_parts[0]
    relative = page_parts[len(site_parts):]
    if not relative:
        file_path = "index.html"
    elif relative[-1].lower().endswith((".html", ".htm", ".xml", ".txt")):
        file_path = "/".join(relative)
    else:
        file_path = "/".join(relative + ["index.html"])
    return {"owner": owner, "repo": repo, "path": file_path, "branch": GITHUB_BRANCH}


def _github_request(url: str, *, token: str = "", method: str = "GET", payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "AI-MEDIA-PRO-Zmeelov-SEO/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(2_000_000)
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        # Never include request headers or credentials in surfaced errors.
        raise RuntimeError(f"GitHub API вернул HTTP {exc.code}. Проверьте доступ репозитория и права токена.") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Не удалось связаться с GitHub API: {type(exc.reason).__name__}.") from None


def read_github_page_file(target: Mapping[str, str], token: str = "") -> tuple[str, str]:
    path = urllib.parse.quote(target["path"], safe="/")
    query = urllib.parse.urlencode({"ref": target.get("branch") or GITHUB_BRANCH})
    url = f"{GITHUB_API}/repos/{target['owner']}/{target['repo']}/contents/{path}?{query}"
    response = _github_request(url, token=token)
    if response.get("type") != "file" or not response.get("content"):
        raise RuntimeError("GitHub API не вернул содержимое HTML-файла.")
    try:
        content = base64.b64decode(response["content"]).decode("utf-8")
    except Exception:
        raise RuntimeError("Не удалось декодировать исходный HTML из GitHub.") from None
    return content, str(response.get("sha") or "")


def _visible_text(fragment: str) -> str:
    fragment = re.sub(r"<[^>]*>", " ", fragment or "")
    return _clean(html.unescape(fragment))


def _get_attr(tag: str, name: str) -> str:
    match = re.search(r"\b" + re.escape(name) + r"""\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", tag, re.I)
    return html.unescape(next((part for part in match.groups() if part is not None), "")) if match else ""


def _set_attr(tag: str, name: str, value: str) -> str:
    escaped = html.escape(value, quote=True)
    pattern = r"\b" + re.escape(name) + r"""\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)"""
    replacement = f'{name}="{escaped}"'
    if re.search(pattern, tag, re.I):
        return re.sub(pattern, replacement, tag, count=1, flags=re.I)
    return tag[:-1].rstrip() + " " + replacement + ">"


def _read_title(source: str) -> str:
    match = re.search(r"<title\b[^>]*>(.*?)</title\s*>", source, re.I | re.S)
    return _visible_text(match.group(1)) if match else ""


def _read_description(source: str) -> str:
    for match in re.finditer(r"<meta\b[^>]*>", source, re.I | re.S):
        tag = match.group(0)
        if _get_attr(tag, "name").casefold() == "description":
            return _clean(_get_attr(tag, "content"))
    return ""


def _read_h1(source: str) -> list[str]:
    return [_visible_text(match.group(2)) for match in re.finditer(r"<h1\b([^>]*)>(.*?)</h1\s*>", source, re.I | re.S)]


def _replace_title(source: str, before: str, after: str) -> str:
    matches = list(re.finditer(r"<title\b[^>]*>(.*?)</title\s*>", source, re.I | re.S))
    current = _visible_text(matches[0].group(1)) if matches else ""
    if len(matches) > 1 or current != ("" if before == "—" else before):
        raise ValueError("Title на сайте отличается от отчёта. Повторите аудит перед созданием нового предложения.")
    replacement = "<title>" + html.escape(after, quote=False) + "</title>"
    if matches:
        match = matches[0]
        return source[:match.start()] + replacement + source[match.end():]
    if re.search(r"</head\s*>", source, re.I):
        return re.sub(r"</head\s*>", replacement + "\n</head>", source, count=1, flags=re.I)
    raise ValueError("В HTML не найден </head>; безопасно добавить Title невозможно.")


def _replace_description(source: str, before: str, after: str) -> str:
    tags = list(re.finditer(r"<meta\b[^>]*>", source, re.I | re.S))
    matches = [match for match in tags if _get_attr(match.group(0), "name").casefold() == "description"]
    current = _get_attr(matches[0].group(0), "content") if matches else ""
    if len(matches) > 1 or _clean(current) != ("" if before == "—" else _clean(before)):
        raise ValueError("Meta description на сайте отличается от отчёта. Повторите аудит перед созданием нового предложения.")
    if matches:
        match = matches[0]
        updated = _set_attr(match.group(0), "content", after)
        return source[:match.start()] + updated + source[match.end():]
    meta = '<meta name="description" content="' + html.escape(after, quote=True) + '">'
    if re.search(r"</head\s*>", source, re.I):
        return re.sub(r"</head\s*>", meta + "\n</head>", source, count=1, flags=re.I)
    raise ValueError("В HTML не найден </head>; безопасно добавить Description невозможно.")


def _replace_h1(source: str, before: str, after: str) -> str:
    matches = list(re.finditer(r"<h1\b([^>]*)>(.*?)</h1\s*>", source, re.I | re.S))
    if len(matches) != 1:
        raise ValueError("Автоматическое изменение H1 доступно только когда на странице ровно один H1.")
    match = matches[0]
    inner = match.group(2)
    if re.search(r"<[a-z][^>]*>", inner, re.I):
        raise ValueError("H1 содержит вложенную HTML-разметку; его нужно изменить вручную.")
    if _visible_text(inner) != ("" if before == "—" else before):
        raise ValueError("H1 на сайте отличается от отчёта. Повторите аудит перед созданием нового предложения.")
    updated = "<h1" + match.group(1) + ">" + html.escape(after, quote=False) + "</h1>"
    return source[:match.start()] + updated + source[match.end():]


def build_html_preview(source: str, changes: list[Mapping[str, Any]]) -> str:
    """Apply only the three explicitly supported SEO fields to a copy of the source."""
    result = str(source or "")
    if not result.strip() or "<html" not in result.lower():
        raise ValueError("Полученный файл не похож на HTML-страницу.")
    supported = {"title": _replace_title, "meta description": _replace_description, "h1": _replace_h1}
    for change in changes:
        field = _clean(change.get("field")).casefold()
        if field not in supported:
            raise ValueError(f"Поле «{change.get('field')}» пока нельзя менять автоматически.")
        before, after = _clean(change.get("before")), _clean(change.get("after"))
        if not after or after == "—":
            raise ValueError(f"Для поля «{change.get('field')}» отсутствует новое значение.")
        result = supported[field](result, before, after)
    return result


def create_change_proposal(db_path: str | Path, *, site: Mapping[str, Any], brief: Mapping[str, Any]) -> dict[str, Any]:
    ensure_seo_change_schema(db_path)
    if not bool(site.get("is_primary")) or _clean(site.get("business_slug")) != "armavirtele-remont":
        raise ValueError("Автоматические изменения разрешены только для основного сайта Армавиртелеремонта.")
    sites = [dict(site)]
    automated_site_id = get_automated_site_id(db_path, sites)
    if automated_site_id != int(site["site_id"]):
        raise ValueError("Этот сайт не назначен единственным автоматизированным сайтом Змеелова.")
    changes = [dict(item) for item in (brief.get("changes") or [])]
    if not changes:
        raise ValueError("В отчёте нет конкретных изменений для предварительного просмотра.")
    target = github_pages_target(str(site["url"]), str(brief.get("page_url") or ""))
    source, blob_sha = read_github_page_file(target)
    if not blob_sha:
        raise RuntimeError("GitHub не вернул SHA текущей версии файла; запись заблокирована.")
    manual_changes = []
    automated_changes = []
    for item in changes:
        field = _clean(item.get("field")).casefold()
        if field == "h1" and len(_read_h1(source)) != 1:
            manual_changes.append(item)
        else:
            automated_changes.append(item)
    if not automated_changes:
        raise ValueError("Для этой страницы нет безопасных автоматических изменений. Структурные правки H1 нужно выполнить вручную.")
    after = build_html_preview(source, automated_changes)
    diff = "".join(difflib.unified_diff(
        source.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="Текущая версия", tofile="Предлагаемая версия",
    ))
    if not diff:
        raise ValueError("Предлагаемые изменения не меняют исходный HTML.")
    proposal_id = uuid.uuid4().hex
    created_at = _now()
    with _connect(db_path) as conn:
        conn.execute("""
            INSERT INTO serp_seo_change_proposals
            (proposal_id, business_id, site_id, site_url, page_url, keyword, state,
             created_at, github_owner, github_repo, github_path, github_branch,
             github_blob_sha, source_sha256, before_html, after_html, diff_text,
             changes_json, result_json, error_text)
            VALUES (?, ?, ?, ?, ?, ?, 'previewed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
        """, (
            proposal_id, int(site["business_id"]), int(site["site_id"]),
            str(site["url"]), str(brief.get("page_url") or ""),
            _clean(brief.get("keyword")), created_at, target["owner"], target["repo"],
            target["path"], target["branch"], blob_sha,
            hashlib.sha256(source.encode("utf-8")).hexdigest(),
            source, after, diff, json.dumps(automated_changes, ensure_ascii=False),
            json.dumps({"manual_changes": manual_changes}, ensure_ascii=False),
        ))
    return {
        "proposal_id": proposal_id, "state": "previewed", "diff": diff,
        "changes": automated_changes, "manual_changes": manual_changes,
        "page_url": str(brief.get("page_url") or ""),
        "github_file": f"{target['owner']}/{target['repo']}/{target['path']}",
    }


def get_change_proposal(db_path: str | Path, proposal_id: str) -> dict[str, Any] | None:
    ensure_seo_change_schema(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM serp_seo_change_proposals WHERE proposal_id=?",
            (str(proposal_id),),
        ).fetchone()
    return dict(row) if row else None


def list_change_proposals(db_path: str | Path, site_id: int, limit: int = 10) -> list[dict[str, Any]]:
    ensure_seo_change_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT proposal_id, page_url, keyword, state, created_at, applied_at, verified_at "
            "FROM serp_seo_change_proposals WHERE site_id=? ORDER BY created_at DESC LIMIT ?",
            (int(site_id), max(1, min(int(limit), 50))),
        ).fetchall()
    return [dict(row) for row in rows]


def reject_change_proposal(db_path: str | Path, proposal_id: str) -> None:
    ensure_seo_change_schema(db_path)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE serp_seo_change_proposals SET state='rejected', error_text='', result_json='{}' "
            "WHERE proposal_id=? AND state='previewed'",
            (str(proposal_id),),
        )
        if cursor.rowcount != 1:
            raise ValueError("Предложение уже обработано или не найдено.")


def approve_and_apply_change(db_path: str | Path, proposal_id: str, *, token: str, confirmation: str) -> dict[str, Any]:
    """Write only the exact previewed content after explicit confirmation and a stale-file check."""
    ensure_seo_change_schema(db_path)
    if confirmation != CONFIRMATION_PHRASE:
        raise ValueError("Для подтверждения введите точную фразу ВНОСИТЬ.")
    if not _clean(token):
        raise ValueError("В Streamlit Secrets не настроен GITHUB_TOKEN.")
    proposal = get_change_proposal(db_path, proposal_id)
    if not proposal or proposal.get("state") != "previewed":
        raise ValueError("Предложение не ожидает подтверждения.")
    target = {
        "owner": proposal["github_owner"], "repo": proposal["github_repo"],
        "path": proposal["github_path"], "branch": proposal["github_branch"],
    }
    current, current_sha = read_github_page_file(target, token=token)
    if current_sha != proposal["github_blob_sha"] or hashlib.sha256(current.encode("utf-8")).hexdigest() != proposal["source_sha256"]:
        raise RuntimeError("Файл сайта изменился после предпросмотра. Запись отменена; сформируйте новый аудит и предпросмотр.")
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE serp_seo_change_proposals SET state='approved', approved_at=? WHERE proposal_id=? AND state='previewed'",
            (_now(), str(proposal_id)),
        )
        if cursor.rowcount != 1:
            raise ValueError("Это предложение уже подтверждено или обработано.")
    encoded = base64.b64encode(proposal["after_html"].encode("utf-8")).decode("ascii")
    path = urllib.parse.quote(proposal["github_path"], safe="/")
    url = f"{GITHUB_API}/repos/{proposal['github_owner']}/{proposal['github_repo']}/contents/{path}"
    try:
        response = _github_request(url, token=token, method="PUT", payload={
            "message": f"SEO: approved updates for {proposal['page_url']}",
            "content": encoded, "sha": proposal["github_blob_sha"],
            "branch": proposal["github_branch"],
        })
    except Exception as write_error:
        # A lost HTTP response must not cause a blind retry of a write that may have succeeded.
        try:
            reconciled, reconciled_sha = read_github_page_file(target, token=token)
        except Exception:
            reconciled, reconciled_sha = "", ""
        if reconciled == proposal["after_html"] and reconciled_sha:
            response = {"content": {"sha": reconciled_sha}, "commit": {}}
        else:
            with _connect(db_path) as conn:
                conn.execute(
                    "UPDATE serp_seo_change_proposals SET state='failed', error_text=? WHERE proposal_id=?",
                    (type(write_error).__name__, str(proposal_id)),
                )
            raise
    commit = response.get("commit") if isinstance(response.get("commit"), Mapping) else {}
    new_sha = str((response.get("content") or {}).get("sha") or "")
    if not new_sha:
        with _connect(db_path) as conn:
            conn.execute(
                "UPDATE serp_seo_change_proposals SET state='failed', error_text='missing_content_sha' WHERE proposal_id=?",
                (str(proposal_id),),
            )
        raise RuntimeError("GitHub не подтвердил SHA записанного файла.")
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE serp_seo_change_proposals SET state='applied', applied_at=?, result_json=? WHERE proposal_id=?",
            (_now(), json.dumps({"commit_sha": commit.get("sha"), "content_sha": new_sha}, ensure_ascii=False), str(proposal_id)),
        )
    saved, saved_sha = read_github_page_file(target, token=token)
    if saved_sha != new_sha or saved != proposal["after_html"]:
        raise RuntimeError("GitHub не подтвердил точное содержимое записанного файла.")
    result: dict[str, Any] = {
        "repository_verified": True, "commit_sha": commit.get("sha"),
        "content_sha": new_sha, "public_site_verified": False,
    }
    try:
        from .site_auditor import _fetch_internal_page
        public_report = _fetch_internal_page(str(proposal["page_url"]))
        expected_changes = json.loads(proposal["changes_json"])
        observed = {
            "title": _read_title(saved),
            "description": _read_description(saved),
            "h1": _read_h1(saved),
        }
        live_ok = public_report.get("status") == "ok"
        for change in expected_changes:
            field = _clean(change.get("field")).casefold()
            if field == "title":
                live_ok = live_ok and _clean(public_report.get("title")) == _clean(change.get("after"))
            elif field == "meta description":
                live_ok = live_ok and _clean(public_report.get("description")) == _clean(change.get("after"))
            elif field == "h1":
                live_ok = live_ok and (public_report.get("h1") or []) == [_clean(change.get("after"))]
        result["public_site_verified"] = bool(live_ok)
        result["public_site_observed"] = {
            "status": public_report.get("status"),
            "title": public_report.get("title"),
            "description": public_report.get("description"),
            "h1": public_report.get("h1"),
        }
        state = "verified" if live_ok else "verification_pending"
    except Exception as exc:
        result["public_site_error"] = type(exc).__name__
        state = "verification_pending"
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE serp_seo_change_proposals SET state=?, verified_at=?, result_json=? WHERE proposal_id=?",
            (state, _now(), json.dumps(result, ensure_ascii=False), str(proposal_id)),
        )
    return {"state": state, **result}


def verify_change_proposal(db_path: str | Path, proposal_id: str) -> dict[str, Any]:
    """Repeat the post-publish check without writing to GitHub."""
    proposal = get_change_proposal(db_path, proposal_id)
    if not proposal or proposal.get("state") not in {"applied", "verification_pending"}:
        raise ValueError("Нет записи, ожидающей проверки публикации.")
    target = {
        "owner": proposal["github_owner"], "repo": proposal["github_repo"],
        "path": proposal["github_path"], "branch": proposal["github_branch"],
    }
    saved, saved_sha = read_github_page_file(target)
    repository_ok = saved_sha != "" and saved == proposal["after_html"]
    result: dict[str, Any] = {
        "repository_verified": repository_ok,
        "content_sha": saved_sha,
        "public_site_verified": False,
    }
    if not repository_ok:
        state = "verification_pending"
        result["public_site_error"] = "GitHub contents API не подтвердил точную версию файла."
    else:
        try:
            from .site_auditor import _fetch_internal_page
            public_report = _fetch_internal_page(str(proposal["page_url"]))
            expected_changes = json.loads(proposal["changes_json"])
            live_ok = public_report.get("status") == "ok"
            for change in expected_changes:
                field = _clean(change.get("field")).casefold()
                if field == "title":
                    live_ok = live_ok and _clean(public_report.get("title")) == _clean(change.get("after"))
                elif field == "meta description":
                    live_ok = live_ok and _clean(public_report.get("description")) == _clean(change.get("after"))
                elif field == "h1":
                    live_ok = live_ok and (public_report.get("h1") or []) == [_clean(change.get("after"))]
            result["public_site_verified"] = bool(live_ok)
            result["public_site_observed"] = {
                "status": public_report.get("status"),
                "title": public_report.get("title"),
                "description": public_report.get("description"),
                "h1": public_report.get("h1"),
            }
            state = "verified" if live_ok else "verification_pending"
        except Exception as exc:
            result["public_site_error"] = type(exc).__name__
            state = "verification_pending"
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE serp_seo_change_proposals SET state=?, verified_at=?, result_json=? WHERE proposal_id=?",
            (state, _now(), json.dumps(result, ensure_ascii=False), str(proposal_id)),
        )
    return {"state": state, **result}


def _secret(st: Any, *names: str) -> str:
    for name in names:
        try:
            value = str(st.secrets.get(name, "") or "").strip()
        except Exception:
            value = ""
        if value:
            return value
    return ""


def render_seo_change_workflow(st: Any, db_path: str, *, business: Mapping[str, Any], site: Mapping[str, Any], brief: Mapping[str, Any]) -> None:
    """Render the preview/approval/write/verification controls inside the SEO specialist."""
    sites = [dict(site)]
    automated_site_id = get_automated_site_id(db_path, sites)
    st.markdown("#### 🔐 Внесение согласованных изменений на сайт")
    if automated_site_id != int(site.get("site_id") or 0) or not bool(site.get("is_primary")):
        st.info("Для этого сайта действует ручной режим: Змеелов готовит рекомендации, Александр помогает выполнить их, но автоматической записи нет.")
        return
    if _clean(site.get("business_slug")) != "armavirtele-remont":
        st.info("Автоматизированный исполнитель пока закреплён только за основным сайтом Армавиртелеремонта.")
        return
    st.caption("Автоматическая запись доступна только для одного основного GitHub Pages сайта. Wix и Clients.site остаются в ручном режиме.")
    st.write(f"Целевой файл определяется из адреса страницы и репозитория GitHub Pages: **{site['url']}**.")
    if not brief.get("changes"):
        st.info("Сначала сформируйте SEO-задание с конкретными изменениями.")
        return

    if st.button("Подготовить предпросмотр изменений", key="zmeelov_seo_prepare_preview"):
        try:
            with st.spinner("Читаю актуальный HTML из GitHub и формирую точный diff…"):
                preview = create_change_proposal(db_path, site=site, brief=brief)
            st.session_state["zmeelov_seo_change_proposal_id"] = preview["proposal_id"]
            st.success("Предпросмотр создан. Ничего на сайте ещё не изменено.")
        except Exception as exc:
            st.error(f"Предпросмотр не создан: {type(exc).__name__}: {exc}")

    proposal_id = st.session_state.get("zmeelov_seo_change_proposal_id")
    proposal = get_change_proposal(db_path, str(proposal_id)) if proposal_id else None
    proposal_matches_context = bool(
        proposal
        and int(proposal.get("site_id") or 0) == int(site["site_id"])
        and _clean(proposal.get("page_url")) == _clean(brief.get("page_url"))
        and _clean(proposal.get("keyword")) == _clean(brief.get("keyword"))
    )
    if proposal and proposal_matches_context:
        st.caption(
            f"Целевой файл: {proposal['github_owner']}/{proposal['github_repo']}/"
            f"{proposal['github_path']} · ветка {proposal['github_branch']}."
        )
        st.markdown("**Точный diff — текущая и предлагаемая версии**")
        st.code(proposal.get("diff_text") or "Нет различий.", language="diff")
        st.caption(f"Статус: {proposal.get('state')} · страница: {proposal.get('page_url')}")
        try:
            manual_changes = json.loads(proposal.get("result_json") or "{}").get("manual_changes") or []
        except Exception:
            manual_changes = []
        if manual_changes:
            st.warning("Эти предложения не включены в автоматическую запись и требуют ручного выполнения из-за структуры HTML:")
            st.dataframe(manual_changes, use_container_width=True, hide_index=True)
        if proposal.get("state") == "previewed":
            token = _secret(st, "GITHUB_TOKEN", "GH_TOKEN")
            if not token:
                st.warning("Предпросмотр доступен, но для записи нужен GITHUB_TOKEN в Streamlit Secrets с правами Contents: Read and write для репозитория сайта. Сам токен в чат передавать не нужно.")
            accepted = st.checkbox(
                "Я проверил diff и подтверждаю именно эти изменения на основном сайте.",
                key=f"zmeelov_seo_accept_{proposal_id}",
            )
            phrase = st.text_input(
                "Для защиты от случайного нажатия введите ВНОСИТЬ",
                key=f"zmeelov_seo_confirm_{proposal_id}",
            )
            if st.button(
                "Подтвердить и внести изменения на сайт",
                key=f"zmeelov_seo_apply_{proposal_id}",
                type="primary",
                disabled=not (bool(token) and accepted and phrase == CONFIRMATION_PHRASE),
            ):
                try:
                    with st.spinner("Записываю одобренную версию в GitHub и проверяю результат…"):
                        result = approve_and_apply_change(
                            db_path, str(proposal_id), token=token, confirmation=phrase,
                        )
                    if result["state"] == "verified":
                        st.success("Изменения записаны и проверены на опубликованной странице.")
                    else:
                        st.warning("GitHub подтвердил запись файла, но опубликованная страница ещё не отразила изменения. Проверку можно повторить после обновления GitHub Pages.")
                    st.json(result)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Изменения не завершены: {type(exc).__name__}: {exc}")
            if st.button("Отклонить это предложение", key=f"zmeelov_seo_reject_{proposal_id}"):
                try:
                    reject_change_proposal(db_path, str(proposal_id))
                    st.session_state.pop("zmeelov_seo_change_proposal_id", None)
                    st.info("Предложение отклонено. Файлы сайта не изменялись.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Не удалось отклонить предложение: {type(exc).__name__}: {exc}")
        elif proposal.get("state") == "failed":
            st.error(
                "GitHub не подтвердил запись. Повторно проверьте репозиторий и создайте новое предложение; "
                f"код причины: {proposal.get('error_text') or 'не указан'}."
            )
        elif proposal.get("state") in {"applied", "verified", "verification_pending"}:
            try:
                st.json(json.loads(proposal.get("result_json") or "{}"))
            except Exception:
                st.caption("Результат записан в журнале изменений.")
            if proposal.get("state") in {"applied", "verification_pending"}:
                if st.button("Повторить проверку опубликованной страницы", key=f"zmeelov_seo_verify_{proposal_id}"):
                    try:
                        with st.spinner("Повторно проверяю версию файла в GitHub и опубликованную страницу…"):
                            verification = verify_change_proposal(db_path, str(proposal_id))
                        if verification["state"] == "verified":
                            st.success("Опубликованная страница соответствует подтверждённым изменениям.")
                        else:
                            st.warning("GitHub хранит согласованную версию, но публичная страница пока не подтверждена.")
                        st.json(verification)
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Проверка не завершена: {type(exc).__name__}: {exc}")

    history = list_change_proposals(db_path, int(site["site_id"]), limit=8)
    if history:
        st.markdown("**История SEO-изменений**")
        st.dataframe(history, use_container_width=True, hide_index=True)
