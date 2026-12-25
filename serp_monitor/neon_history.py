"""Optional Neon mirror for Zmeelov SERP history.

SERP tables are isolated from publishing and Yandex Direct report history.
Local SQLite remains the working registry and fallback.
"""
from __future__ import annotations
import hashlib, json
from typing import Any
from urllib.parse import urlsplit

def _target_key(target: dict[str, Any]) -> str:
    fields = (
        str(target.get("business_slug") or target.get("business_id") or ""),
        str(target.get("keyword") or ""),
        str(target.get("location_name") or ""),
        str(target.get("country_code") or ""),
        str(target.get("search_engine") or ""),
        str(target.get("language") or ""),
    )
    return hashlib.sha256("\x1f".join(fields).encode("utf-8")).hexdigest()

def _normalize_domain(value: Any) -> str:
    """Normalize Unicode or ASCII hostnames to the same IDNA ASCII form."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def _safe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: операция записи SERP-истории в Neon не выполнена."

def _connection(db_path):
    from publishing.store import get_database_provider, connect
    if get_database_provider() != "neon_postgresql":
        return None
    return connect(db_path)

def ensure_neon_serp_schema(db_path) -> bool:
    conn = _connection(db_path)
    if conn is None:
        return False
    with conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS zmeelov_serp_run_journal (
          run_key TEXT PRIMARY KEY, target_key TEXT NOT NULL, business_slug TEXT NOT NULL DEFAULT '',
          query_text TEXT NOT NULL DEFAULT '', location_name TEXT NOT NULL DEFAULT '',
          country_code TEXT NOT NULL DEFAULT '', search_engine TEXT NOT NULL DEFAULT '',
          language TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL, status TEXT NOT NULL,
          started_at TEXT NOT NULL, finished_at TEXT NOT NULL, duration_ms BIGINT NOT NULL DEFAULT 0,
          http_status INTEGER, organic_count INTEGER NOT NULL DEFAULT 0, ad_count INTEGER NOT NULL DEFAULT 0,
          error_type TEXT NOT NULL DEFAULT '', error_message TEXT NOT NULL DEFAULT '',
          metadata_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_zmeelov_serp_runs_target_time
          ON zmeelov_serp_run_journal(target_key, started_at DESC);
        CREATE TABLE IF NOT EXISTS zmeelov_serp_snapshots (
          snapshot_id TEXT PRIMARY KEY, target_key TEXT NOT NULL, business_slug TEXT NOT NULL DEFAULT '',
          query_text TEXT NOT NULL, location_name TEXT NOT NULL, country_code TEXT NOT NULL DEFAULT '',
          search_engine TEXT NOT NULL, language TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL,
          status TEXT NOT NULL, captured_at TEXT NOT NULL, http_status INTEGER,
          organic_count INTEGER NOT NULL DEFAULT 0, ad_count INTEGER NOT NULL DEFAULT 0,
          raw_result_count INTEGER NOT NULL DEFAULT 0, reliability TEXT NOT NULL,
          metadata_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_zmeelov_serp_snapshots_target_time
          ON zmeelov_serp_snapshots(target_key, captured_at DESC);
        CREATE TABLE IF NOT EXISTS zmeelov_serp_snapshot_results (
          result_id BIGSERIAL PRIMARY KEY, snapshot_id TEXT NOT NULL,
          result_type TEXT NOT NULL, position INTEGER, domain TEXT NOT NULL DEFAULT '',
          result_url TEXT NOT NULL DEFAULT '', result_title TEXT NOT NULL DEFAULT '',
          snippet TEXT NOT NULL DEFAULT '', ad_text TEXT NOT NULL DEFAULT '',
          advertiser TEXT NOT NULL DEFAULT '', display_url TEXT NOT NULL DEFAULT '',
          is_owned BOOLEAN NOT NULL DEFAULT FALSE, site_url TEXT NOT NULL DEFAULT '',
          raw_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_zmeelov_serp_results_snapshot
          ON zmeelov_serp_snapshot_results(snapshot_id, result_type, position);
        CREATE TABLE IF NOT EXISTS zmeelov_serp_owned_site_positions (
          observation_id BIGSERIAL PRIMARY KEY, snapshot_id TEXT NOT NULL,
          target_key TEXT NOT NULL, business_slug TEXT NOT NULL DEFAULT '',
          site_url TEXT NOT NULL, site_label TEXT NOT NULL DEFAULT '',
          position INTEGER NOT NULL, page_url TEXT NOT NULL, result_title TEXT NOT NULL DEFAULT '',
          checked_at TEXT NOT NULL, provider TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_zmeelov_serp_owned_site_time
          ON zmeelov_serp_owned_site_positions(site_url, checked_at DESC);
        """)
    return True

def mirror_run(db_path, *, run_key, target, provider, status, started_at, finished_at,
               duration_ms=0, http_status=None, organic_count=0, ad_count=0,
               error_type="", error_message="", metadata=None) -> dict[str, str]:
    try:
        from publishing.store import get_database_provider
        if get_database_provider() != "neon_postgresql":
            return {"status": "not_configured"}
        ensure_neon_serp_schema(db_path)
        conn = _connection(db_path)
        with conn:
            conn.execute("""INSERT INTO zmeelov_serp_run_journal
              (run_key,target_key,business_slug,query_text,location_name,country_code,search_engine,
               language,provider,status,started_at,finished_at,duration_ms,http_status,organic_count,
               ad_count,error_type,error_message,metadata_json)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(run_key) DO NOTHING""",
              (run_key,_target_key(target),str(target.get("business_slug") or ""),
               str(target.get("keyword") or ""),str(target.get("location_name") or ""),
               str(target.get("country_code") or ""),str(target.get("search_engine") or ""),
               str(target.get("language") or ""),provider,status,started_at,finished_at,
               max(0,int(duration_ms)),http_status,max(0,int(organic_count)),max(0,int(ad_count)),
               str(error_type or ""),str(error_message or "")[:500],
               json.dumps(metadata or {},ensure_ascii=False,default=str)))
        return {"status": "saved"}
    except Exception as exc:
        return {"status": "error", "reason": _safe_error(exc)}

def mirror_snapshot(db_path, *, snapshot_id, target, snapshot, provider, status,
                    owned_sites: list[dict[str, Any]] | None = None,
                    reliability: str = "provider_measured",
                    metadata: dict[str, Any] | None = None) -> dict[str, str]:
    try:
        from publishing.store import get_database_provider
        if get_database_provider() != "neon_postgresql":
            return {"status": "not_configured"}
        ensure_neon_serp_schema(db_path)
        conn = _connection(db_path)
        target_key = _target_key(target)
        captured_at = str(snapshot.get("checked_at") or "")
        organic = list(snapshot.get("organic") or [])
        ads = list(snapshot.get("ads") or [])
        site_by_domain = {}
        for site in owned_sites or []:
            domain = _normalize_domain(site.get("domain") or site.get("url"))
            if domain:
                site_by_domain[domain] = site
        with conn:
            conn.execute("""INSERT INTO zmeelov_serp_snapshots
              (snapshot_id,target_key,business_slug,query_text,location_name,country_code,
               search_engine,language,provider,status,captured_at,http_status,organic_count,
               ad_count,raw_result_count,reliability,metadata_json)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(snapshot_id) DO NOTHING""",
              (snapshot_id,target_key,str(target.get("business_slug") or ""),
               str(target.get("keyword") or ""),str(target.get("location_name") or ""),
               str(target.get("country_code") or ""),str(target.get("search_engine") or ""),
               str(target.get("language") or ""),provider,status,captured_at,
               snapshot.get("http_status"),len(organic),len(ads),
               int(snapshot.get("raw_result_count") or len(organic)+len(ads)),
               reliability,json.dumps(metadata or {},ensure_ascii=False,default=str)))
            for result_type, items in (("organic",organic),("ad",ads)):
                for index,item in enumerate(items,1):
                    url=str(item.get("url") or "").strip()
                    if not url:
                        continue
                    domain = _normalize_domain(url)
                    site = None
                    if result_type == "organic":
                        site = next((
                            entry for own_domain, entry in site_by_domain.items()
                            if domain == own_domain or domain.endswith("." + own_domain)
                        ), None)
                    conn.execute("""INSERT INTO zmeelov_serp_snapshot_results
                      (snapshot_id,result_type,position,domain,result_url,result_title,snippet,
                       ad_text,advertiser,display_url,is_owned,site_url,raw_json)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (snapshot_id,result_type,int(item.get("position") or index),domain,url,
                       str(item.get("title") or ""),str(item.get("snippet") or ""),
                       str(item.get("ad_text") or ""),str(item.get("advertiser") or ""),
                       str(item.get("display_url") or ""),bool(site),str(site.get("url") or "") if site else "",
                       json.dumps(item,ensure_ascii=False,default=str)))
                    if site and reliability == "provider_measured":
                        conn.execute("""INSERT INTO zmeelov_serp_owned_site_positions
                          (snapshot_id,target_key,business_slug,site_url,site_label,position,page_url,
                           result_title,checked_at,provider,metadata_json)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                          (snapshot_id,target_key,str(target.get("business_slug") or ""),
                           str(site.get("url") or ""),str(site.get("label") or ""),
                           int(item.get("position") or index),url,str(item.get("title") or ""),
                           captured_at,provider,json.dumps({"reliability":"provider_measured",
                           "query":target.get("keyword"),"region":target.get("location_name"),
                           "search_engine":target.get("search_engine")},ensure_ascii=False)))
        return {"status": "saved"}
    except Exception as exc:
        return {"status": "error", "reason": _safe_error(exc)}


def load_neon_serp_sources(db_path, *, business_slug=None, keyword=None, region=None,
                           search_engine=None, site_url=None, date_from=None, date_to=None, limit=2000):
    """Read the mirrored SERP history for analytics; never creates or mutates schema."""
    from publishing.store import get_database_provider, connect
    if get_database_provider() != "neon_postgresql":
        return {"available": False}
    try:
        conn = connect(db_path)
        with conn:
            conn.execute("SET TRANSACTION READ ONLY")
            where = ["1=1"]
            params = []
            for column, value in (("business_slug", business_slug), ("query_text", keyword),
                                  ("location_name", region), ("search_engine", search_engine)):
                if value:
                    where.append(f"{column}=?"); params.append(str(value))
            if date_from:
                where.append("substr(captured_at,1,10)>=?"); params.append(str(date_from))
            if date_to:
                where.append("substr(captured_at,1,10)<=?"); params.append(str(date_to))
            headers = conn.execute(
                f"SELECT * FROM zmeelov_serp_snapshots WHERE {' AND '.join(where)} "
                "ORDER BY captured_at DESC LIMIT ?",
                params + [max(1,min(int(limit),5000))]
            ).fetchall()
            headers = [dict(row) for row in headers]
            if not headers:
                return {"available": True, "has_data": False, "snapshot_headers": [],
                        "snapshot_results": [], "serp_rows": [], "competitor_rows": [],
                        "owned_site_rows": [], "run_journal": []}
            ids = [str(row["snapshot_id"]) for row in headers]
            marks = ",".join("?" for _ in ids)
            raw_results = conn.execute(
                f"SELECT * FROM zmeelov_serp_snapshot_results WHERE snapshot_id IN ({marks}) "
                "ORDER BY snapshot_id,result_type,position", ids
            ).fetchall()
            results = [dict(row) for row in raw_results]
            serp_rows, competitor_rows, owned_rows = [], [], []
            header_by_id = {str(row["snapshot_id"]): row for row in headers}
            for row in results:
                header = header_by_id.get(str(row["snapshot_id"]), {})
                row["reliability"] = header.get("reliability") or ""
                row["provider"] = header.get("provider") or ""
                row["captured_at"] = header.get("captured_at") or ""
                metadata = {}
                try:
                    metadata = json.loads(row.get("raw_json") or "{}")
                except (TypeError, ValueError):
                    pass
                reliability = str(header.get("reliability") or "")
                normalized = {
                    "snapshot_id": row["snapshot_id"], "position": row.get("position"),
                    "url": row.get("result_url") or "", "domain": row.get("domain") or "",
                    "page_url": row.get("result_url") or "", "result_title": row.get("result_title") or "",
                    "snippet": row.get("snippet") or "", "ad_text": row.get("ad_text") or "",
                    "display_url": row.get("display_url") or "", "advertiser_name": row.get("advertiser") or "",
                    "result_type": row.get("result_type"), "source": header.get("provider") or "",
                    "rank_reliability": reliability, "metadata": metadata,
                    "is_owned": bool(row.get("is_owned")),
                    "keyword": header.get("query_text"), "region": header.get("location_name"),
                    "search_engine": header.get("search_engine"),
                }
                if row.get("result_type") == "organic" and reliability == "provider_measured":
                    if not site_url or str(row.get("site_url") or "") == str(site_url):
                        serp_rows.append(normalized)
                if row.get("result_type") == "organic" and row.get("is_owned") and reliability == "provider_measured":
                    if site_url and str(row.get("site_url") or "") != str(site_url):
                        continue
                    owned_rows.append({
                        "snapshot_id": row["snapshot_id"], "site_url": row.get("site_url") or "",
                        "position": row.get("position"), "page_url": row.get("result_url") or "",
                        "result_title": row.get("result_title") or "", "checked_at": header.get("captured_at"),
                        "provider": header.get("provider"), "keyword": header.get("query_text"),
                        "region": header.get("location_name"), "search_engine": header.get("search_engine"),
                    })
                elif row.get("result_type") == "ad" or (row.get("result_type") == "organic" and not row.get("is_owned")):
                    normalized["canonical_domain"] = row.get("domain") or ""
                    normalized["display_name"] = row.get("advertiser") or row.get("result_title") or ""
                    competitor_rows.append(normalized)
            run_where = ["1=1"]
            run_params = []
            for column, value in (("business_slug", business_slug), ("query_text", keyword),
                                  ("location_name", region), ("search_engine", search_engine)):
                if value:
                    run_where.append(f"{column}=?"); run_params.append(str(value))
            if date_from:
                run_where.append("substr(started_at,1,10)>=?"); run_params.append(str(date_from))
            if date_to:
                run_where.append("substr(started_at,1,10)<=?"); run_params.append(str(date_to))
            runs = conn.execute(
                f"SELECT * FROM zmeelov_serp_run_journal WHERE {' AND '.join(run_where)} "
                "ORDER BY started_at DESC LIMIT ?",
                run_params + [max(1,min(int(limit),5000))]
            ).fetchall()
            return {"available": True, "has_data": True, "snapshot_headers": headers,
                    "snapshot_results": results, "serp_rows": serp_rows,
                    "competitor_rows": competitor_rows, "owned_site_rows": owned_rows,
                    "run_journal": [dict(row) for row in runs]}
    except Exception as exc:
        return {"available": True, "has_data": False, "error": _safe_error(exc),
                "snapshot_headers": [], "snapshot_results": [], "serp_rows": [],
                "competitor_rows": [], "owned_site_rows": [], "run_journal": []}

def load_neon_assisted_snapshots(db_path, *, limit=100):
    """Read GPT/assistant snapshots saved by the dedicated Neon receiver.

    This is deliberately independent of the currently selected query target.
    The receiver's Neon rows are the source of truth; the Streamlit app only
    caches them locally after a successful read.
    """
    from publishing.store import get_database_provider, connect

    if get_database_provider() != "neon_postgresql":
        return {"available": False, "reason": "Neon не настроен.", "snapshots": []}
    try:
        cap = max(1, min(int(limit), 500))
        with connect(db_path) as conn:
            headers = conn.execute(
                """SELECT snapshot_id, business_slug, query_text, location_name,
                          country_code, search_engine, language, provider, status,
                          captured_at, organic_count, ad_count, raw_result_count,
                          reliability, metadata_json
                   FROM zmeelov_serp_snapshots
                   WHERE provider='chatgpt_assisted'
                   ORDER BY captured_at DESC
                   LIMIT ?""",
                (cap,),
            ).fetchall()
            snapshots = []
            for header_row in headers:
                header = dict(header_row)
                rows = conn.execute(
                    """SELECT result_type, position, domain, result_url, result_title,
                              snippet, ad_text, advertiser, display_url, raw_json
                       FROM zmeelov_serp_snapshot_results
                       WHERE snapshot_id=?
                       ORDER BY result_type, position""",
                    (str(header["snapshot_id"]),),
                ).fetchall()
                organic, ads = [], []
                for result_row in rows:
                    item = dict(result_row)
                    try:
                        raw = json.loads(item.get("raw_json") or "{}")
                    except (TypeError, ValueError):
                        raw = {}
                    if not isinstance(raw, dict):
                        raw = {}
                    normalized = {
                        **raw,
                        "position": item.get("position"),
                        "url": item.get("result_url") or raw.get("url") or "",
                        "title": item.get("result_title") or raw.get("title") or "",
                        "snippet": item.get("snippet") or raw.get("snippet") or "",
                        "ad_text": item.get("ad_text") or raw.get("ad_text") or "",
                        "advertiser": item.get("advertiser") or raw.get("advertiser") or "",
                        "display_url": item.get("display_url") or raw.get("display_url") or "",
                        "domain": item.get("domain") or "",
                    }
                    (ads if item.get("result_type") == "ad" else organic).append(normalized)
                try:
                    metadata = json.loads(header.get("metadata_json") or "{}")
                except (TypeError, ValueError):
                    metadata = {}
                snapshots.append({
                    "snapshot_id": str(header["snapshot_id"]),
                    "target": {
                        "business_slug": header.get("business_slug") or "",
                        "query": header.get("query_text") or "",
                        "location": header.get("location_name") or "",
                        "country_code": header.get("country_code") or "",
                        "search_engine": header.get("search_engine") or "",
                        "language": header.get("language") or "",
                    },
                    "snapshot": {
                        "checked_at": header.get("captured_at") or "",
                        "organic": organic,
                        "ads": ads,
                        "raw_result_count": int(header.get("raw_result_count") or len(organic) + len(ads)),
                    },
                    "provider": header.get("provider") or "chatgpt_assisted",
                    "status": header.get("status") or "partial",
                    "reliability": header.get("reliability") or "unverified_assistant_observation",
                    "metadata": metadata if isinstance(metadata, dict) else {},
                    "organic_count": int(header.get("organic_count") or len(organic)),
                    "ad_count": int(header.get("ad_count") or len(ads)),
                })
        return {"available": True, "snapshots": snapshots}
    except Exception as exc:
        return {"available": True, "snapshots": [],
                "error": _safe_error(exc)}

