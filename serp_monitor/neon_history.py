"""Optional Neon mirror for Zmeelov SERP history.

SERP tables are isolated from publishing and Yandex Direct report history.
Local SQLite remains the working registry and fallback.
"""
from __future__ import annotations
import hashlib, json
from typing import Any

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
        conn = _connection(db_path)
        if conn is None:
            return {"status": "not_configured"}
        ensure_neon_serp_schema(db_path)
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
        conn = _connection(db_path)
        if conn is None:
            return {"status": "not_configured"}
        ensure_neon_serp_schema(db_path)
        target_key = _target_key(target)
        captured_at = str(snapshot.get("checked_at") or "")
        organic = list(snapshot.get("organic") or [])
        ads = list(snapshot.get("ads") or [])
        site_by_domain = {}
        for site in owned_sites or []:
            domain = str(site.get("domain") or "")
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
                    from urllib.parse import urlsplit
                    domain=(urlsplit(url).hostname or "").lower().removeprefix("www.")
                    site=site_by_domain.get(domain) if result_type=="organic" else None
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
