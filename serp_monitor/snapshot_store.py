"""Isolated SERP snapshot history, owned-site positions and run journal."""
from __future__ import annotations
import json, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _domain(value):
    """Normalize URL hosts to ASCII IDNA for consistent storage and matching."""
    raw=str(value or "").strip()
    try:
        host=(urlsplit(raw if "://" in raw else f"https://{raw}").hostname or "").rstrip(".")
        host=host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host

def _connect(db_path):
    path=Path(db_path); path.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(path,timeout=15); conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def ensure_serp_snapshot_schema(db_path):
    with _connect(db_path) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS serp_run_journal(
          run_key TEXT PRIMARY KEY,target_id INTEGER NOT NULL,provider TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('success','partial','error')),
          started_at TEXT NOT NULL,finished_at TEXT NOT NULL,duration_ms INTEGER NOT NULL DEFAULT 0,
          http_status INTEGER,organic_count INTEGER NOT NULL DEFAULT 0,ad_count INTEGER NOT NULL DEFAULT 0,
          error_type TEXT NOT NULL DEFAULT '',error_message TEXT NOT NULL DEFAULT '',
          query_text TEXT NOT NULL DEFAULT '',location_name TEXT NOT NULL DEFAULT '',
          country_code TEXT NOT NULL DEFAULT '',search_engine TEXT NOT NULL DEFAULT '',
          metadata_json TEXT NOT NULL DEFAULT '{}',
          FOREIGN KEY(target_id) REFERENCES serp_query_targets(target_id));
        CREATE INDEX IF NOT EXISTS idx_serp_run_journal_target_time ON serp_run_journal(target_id,started_at DESC);
        CREATE TABLE IF NOT EXISTS serp_snapshot_headers(
          snapshot_id TEXT PRIMARY KEY,target_id INTEGER NOT NULL,captured_at TEXT NOT NULL,
          provider TEXT NOT NULL,status TEXT NOT NULL,query_text TEXT NOT NULL,location_name TEXT NOT NULL,
          country_code TEXT NOT NULL DEFAULT '',search_engine TEXT NOT NULL,language TEXT NOT NULL DEFAULT '',
          http_status INTEGER,organic_count INTEGER NOT NULL DEFAULT 0,ad_count INTEGER NOT NULL DEFAULT 0,
          raw_result_count INTEGER NOT NULL DEFAULT 0,reliability TEXT NOT NULL DEFAULT 'provider_measured',
          metadata_json TEXT NOT NULL DEFAULT '{}',
          FOREIGN KEY(target_id) REFERENCES serp_query_targets(target_id));
        CREATE INDEX IF NOT EXISTS idx_serp_snapshot_headers_target_time ON serp_snapshot_headers(target_id,captured_at DESC);
        CREATE TABLE IF NOT EXISTS serp_snapshot_results(
          result_id INTEGER PRIMARY KEY AUTOINCREMENT,snapshot_id TEXT NOT NULL,
          result_type TEXT NOT NULL CHECK(result_type IN ('organic','ad')),position INTEGER,
          domain TEXT NOT NULL DEFAULT '',result_url TEXT NOT NULL DEFAULT '',result_title TEXT NOT NULL DEFAULT '',
          snippet TEXT NOT NULL DEFAULT '',ad_text TEXT NOT NULL DEFAULT '',advertiser TEXT NOT NULL DEFAULT '',
          display_url TEXT NOT NULL DEFAULT '',is_owned INTEGER NOT NULL DEFAULT 0,site_id INTEGER,
          raw_json TEXT NOT NULL DEFAULT '{}',
          FOREIGN KEY(snapshot_id) REFERENCES serp_snapshot_headers(snapshot_id) ON DELETE CASCADE,
          FOREIGN KEY(site_id) REFERENCES serp_business_sites(site_id));
        CREATE INDEX IF NOT EXISTS idx_serp_snapshot_results_snapshot ON serp_snapshot_results(snapshot_id,result_type,position);
        CREATE TABLE IF NOT EXISTS serp_owned_site_observations(
          observation_id INTEGER PRIMARY KEY AUTOINCREMENT,snapshot_id TEXT NOT NULL,target_id INTEGER NOT NULL,
          business_id INTEGER NOT NULL,site_id INTEGER NOT NULL,position INTEGER NOT NULL,page_url TEXT NOT NULL,
          result_title TEXT NOT NULL DEFAULT '',checked_at TEXT NOT NULL,provider TEXT NOT NULL,
          metadata_json TEXT NOT NULL DEFAULT '{}',
          FOREIGN KEY(snapshot_id) REFERENCES serp_snapshot_headers(snapshot_id) ON DELETE CASCADE,
          FOREIGN KEY(target_id) REFERENCES serp_query_targets(target_id),
          FOREIGN KEY(business_id) REFERENCES serp_businesses(business_id),
          FOREIGN KEY(site_id) REFERENCES serp_business_sites(site_id));
        CREATE INDEX IF NOT EXISTS idx_serp_owned_site_time ON serp_owned_site_observations(site_id,checked_at DESC);
        """)

def _owned_sites(conn,business_id,target_id=None):
    assignment_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='serp_site_query_assignments'"
    ).fetchone()
    if target_id is not None and assignment_table:
        rows=conn.execute(
            """SELECT s.site_id,s.url FROM serp_business_sites s
               JOIN serp_site_query_assignments a ON a.site_id=s.site_id
               WHERE s.business_id=? AND s.is_active=1 AND a.target_id=?""",
            (int(business_id),int(target_id))
        ).fetchall()
    else:
        rows=conn.execute(
            "SELECT site_id,url FROM serp_business_sites WHERE business_id=? AND is_active=1",
            (int(business_id),)
        ).fetchall()
    return [{"site_id":int(r["site_id"]),"url":r["url"],"domain":_domain(r["url"])} for r in rows]

def _owned_match(domain,sites):
    return next((s for s in sites if s["domain"] and (domain==s["domain"] or domain.endswith("."+s["domain"]))),None)

def save_serp_run(db_path,*,target,provider,status,started_at,finished_at,duration_ms=0,
                  http_status=None,organic_count=0,ad_count=0,error_type="",error_message="",metadata=None):
    ensure_serp_snapshot_schema(db_path); key=uuid.uuid4().hex
    with _connect(db_path) as conn:
        conn.execute("""INSERT INTO serp_run_journal
        (run_key,target_id,provider,status,started_at,finished_at,duration_ms,http_status,
         organic_count,ad_count,error_type,error_message,query_text,location_name,country_code,
         search_engine,metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (key,int(target["target_id"]),provider,status,started_at,finished_at,max(0,int(duration_ms)),
         http_status,max(0,int(organic_count)),max(0,int(ad_count)),str(error_type or ""),
         str(error_message or "")[:500],str(target.get("keyword") or ""),str(target.get("location_name") or ""),
         str(target.get("country_code") or ""),str(target.get("search_engine") or ""),
         json.dumps(metadata or {},ensure_ascii=False)))
    return key

def save_serp_snapshot(db_path,*,target,snapshot,provider,status,started_at,duration_ms=0):
    ensure_serp_snapshot_schema(db_path)
    snapshot_id=uuid.uuid4().hex; captured=str(snapshot.get("checked_at") or _now())
    organic=list(snapshot.get("organic") or []); ads=list(snapshot.get("ads") or [])
    all_sites=list_all_owned_sites(db_path,int(target["business_id"]))
    with _connect(db_path) as conn:
        assigned_sites=_owned_sites(conn,int(target["business_id"]),int(target["target_id"]))
        conn.execute("""INSERT INTO serp_snapshot_headers
        (snapshot_id,target_id,captured_at,provider,status,query_text,location_name,country_code,
         search_engine,language,http_status,organic_count,ad_count,raw_result_count,reliability,metadata_json)
         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (snapshot_id,int(target["target_id"]),captured,provider,status,str(target.get("keyword") or ""),
         str(target.get("location_name") or ""),str(target.get("country_code") or ""),
         str(target.get("search_engine") or ""),str(target.get("language") or ""),snapshot.get("http_status"),
         len(organic),len(ads),int(snapshot.get("raw_result_count") or len(organic)+len(ads)),
         "provider_measured",json.dumps({"warnings":snapshot.get("warnings") or [],
         "region_id":snapshot.get("region_id",""),"duration_ms":int(duration_ms),"provider_metadata":snapshot.get("provider_metadata") or {}},ensure_ascii=False)))
        for kind,items in (("organic",organic),("ad",ads)):
            for idx,item in enumerate(items,1):
                url=str(item.get("url") or "").strip(); domain=_domain(url)
                if not url or not domain: continue
                try: pos=int(item.get("position") or idx)
                except (TypeError,ValueError): pos=idx
                owned=_owned_match(domain,all_sites)
                assigned_owned=_owned_match(domain,assigned_sites) if kind=="organic" else None
                conn.execute("""INSERT INTO serp_snapshot_results
                (snapshot_id,result_type,position,domain,result_url,result_title,snippet,ad_text,
                 advertiser,display_url,is_owned,site_id,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (snapshot_id,kind,pos,domain,url,str(item.get("title") or ""),str(item.get("snippet") or ""),
                 str(item.get("ad_text") or ""),str(item.get("advertiser") or ""),
                 str(item.get("display_url") or ""),int(bool(owned)),owned["site_id"] if owned else None,
                 json.dumps(item,ensure_ascii=False,default=str)))
                if assigned_owned:
                    conn.execute("""INSERT INTO serp_owned_site_observations
                    (snapshot_id,target_id,business_id,site_id,position,page_url,result_title,checked_at,provider,metadata_json)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (snapshot_id,int(target["target_id"]),int(target["business_id"]),assigned_owned["site_id"],pos,url,
                     str(item.get("title") or ""),captured,provider,json.dumps({"reliability":"provider_measured",
                     "query":target.get("keyword"),"region":target.get("location_name"),
                     "search_engine":target.get("search_engine")},ensure_ascii=False)))
    # Preserve compatibility with the original position history.
    from .query_registry import save_position_snapshot
    for idx,item in enumerate(organic,1):
        url=str(item.get("url") or "").strip()
        if not url: continue
        try: pos=int(item.get("position") or idx)
        except (TypeError,ValueError): pos=idx
        save_position_snapshot(db_path,target_id=int(target["target_id"]),position=pos,source=provider,
          result_url=url,result_title=str(item.get("title") or ""),checked_at=captured,
          metadata={"snapshot_id":snapshot_id,"reliability":"provider_measured","domain":_domain(url),
                    "is_owned":bool(_owned_match(_domain(url),all_sites)),
                    "site_id":(_owned_match(_domain(url),all_sites) or {}).get("site_id")})
    # Do not mix any company-owned results into the competitor table.
    from .competitor_monitor import record_competitor_observation
    for kind,items in (("organic",organic),("ad",ads)):
        for idx,item in enumerate(items,1):
            url=str(item.get("url") or "").strip(); domain=_domain(url)
            if not url or not domain: continue
            if _owned_match(domain,all_sites): continue
            try: pos=int(item.get("position") or idx)
            except (TypeError,ValueError): pos=idx
            record_competitor_observation(db_path,target_id=int(target["target_id"]),result_type=kind,
              website=url,position=pos,source=provider,display_name=str(item.get("advertiser") or item.get("title") or ""),
              page_url=url,result_title=str(item.get("title") or ""),snippet=str(item.get("snippet") or ""),
              ad_text=str(item.get("ad_text") or ""),advertiser_name=str(item.get("advertiser") or ""),
              display_url=str(item.get("display_url") or ""),checked_at=captured,
              metadata={"snapshot_id":snapshot_id,"provider":provider,"reliability":"provider_measured"})
    run_key=save_serp_run(db_path,target=target,provider=provider,status=status,started_at=started_at,finished_at=_now(),
      duration_ms=duration_ms,http_status=snapshot.get("http_status"),organic_count=len(organic),ad_count=len(ads),
      metadata={"snapshot_id":snapshot_id,"raw_result_count":snapshot.get("raw_result_count",len(organic)+len(ads)),
      "warnings":snapshot.get("warnings") or [],"provider_metadata":snapshot.get("provider_metadata") or {},"region_id":snapshot.get("region_id","")})
    from .neon_history import mirror_snapshot, mirror_run
    neon_snapshot=mirror_snapshot(db_path,snapshot_id=snapshot_id,target=target,snapshot=snapshot,
      provider=provider,status=status,owned_sites=all_sites,metadata={"warnings":snapshot.get("warnings") or [],"provider_metadata":snapshot.get("provider_metadata") or {}})
    neon_run=mirror_run(db_path,run_key=run_key,target=target,provider=provider,status=status,
      started_at=started_at,finished_at=_now(),duration_ms=duration_ms,
      http_status=snapshot.get("http_status"),organic_count=len(organic),ad_count=len(ads),
      metadata={"snapshot_id":snapshot_id,"snapshot_sync":neon_snapshot,"provider_metadata":snapshot.get("provider_metadata") or {}})
    with _connect(db_path) as conn:
        conn.execute("UPDATE serp_run_journal SET metadata_json=? WHERE run_key=?",
          (json.dumps({"snapshot_id":snapshot_id,"snapshot_sync":neon_snapshot,
                       "run_sync":neon_run,"warnings":snapshot.get("warnings") or [],"provider_metadata":snapshot.get("provider_metadata") or {}},ensure_ascii=False),run_key))
    return {"snapshot_id":snapshot_id,"organic_count":len(organic),"ad_count":len(ads),
            "neon_sync":neon_snapshot,"neon_run_sync":neon_run}


def save_assisted_serp_snapshot(db_path, *, target, snapshot, provider="chatgpt_assisted"):
    """Save GPT-assisted observations without marking them as measured positions."""
    ensure_serp_snapshot_schema(db_path)
    snapshot_id=uuid.uuid4().hex; captured=str(snapshot.get("checked_at") or _now())
    organic=list(snapshot.get("organic") or []); ads=list(snapshot.get("ads") or [])
    sites=list_all_owned_sites(db_path,int(target["business_id"]))
    with _connect(db_path) as conn:
        conn.execute("""INSERT INTO serp_snapshot_headers
          (snapshot_id,target_id,captured_at,provider,status,query_text,location_name,country_code,
           search_engine,language,http_status,organic_count,ad_count,raw_result_count,reliability,metadata_json)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (snapshot_id,int(target["target_id"]),captured,provider,"partial",str(target.get("keyword") or ""),
           str(target.get("location_name") or ""),str(target.get("country_code") or ""),
           str(target.get("search_engine") or ""),str(target.get("language") or ""),None,
           len(organic),len(ads),len(organic)+len(ads),"unverified_assistant_observation",
           json.dumps({"collection_method":"chatgpt_assisted_import",
             "warning":"Не является воспроизводимым замером API."},ensure_ascii=False)))
        for kind,items in (("organic",organic),("ad",ads)):
            for idx,item in enumerate(items,1):
                url=str(item.get("url") or "").strip(); domain=_domain(url)
                if not url or not domain: continue
                try: pos=int(item.get("position") or idx)
                except (TypeError,ValueError): pos=idx
                owned=_owned_match(domain,sites)
                conn.execute("""INSERT INTO serp_snapshot_results
                  (snapshot_id,result_type,position,domain,result_url,result_title,snippet,ad_text,
                   advertiser,display_url,is_owned,site_id,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (snapshot_id,kind,pos,domain,url,str(item.get("title") or ""),str(item.get("snippet") or ""),
                   str(item.get("ad_text") or ""),str(item.get("advertiser") or ""),
                   str(item.get("display_url") or ""),int(bool(owned)),owned["site_id"] if owned else None,
                   json.dumps(item,ensure_ascii=False,default=str)))
    run_key=save_serp_run(db_path,target=target,provider=provider,status="partial",started_at=captured,
      finished_at=_now(),organic_count=len(organic),ad_count=len(ads),
      metadata={"snapshot_id":snapshot_id,"reliability":"unverified_assistant_observation",
                "collection_method":"chatgpt_assisted_import"})
    from .neon_history import mirror_snapshot, mirror_run
    neon_snapshot=mirror_snapshot(db_path,snapshot_id=snapshot_id,target=target,snapshot=snapshot,
      provider=provider,status="partial",owned_sites=sites,
      reliability="unverified_assistant_observation",
      metadata={"collection_method":"chatgpt_assisted_import"})
    neon_run=mirror_run(db_path,run_key=run_key,target=target,provider=provider,status="partial",
      started_at=captured,finished_at=_now(),organic_count=len(organic),ad_count=len(ads),
      metadata={"snapshot_id":snapshot_id,"reliability":"unverified_assistant_observation",
                "snapshot_sync":neon_snapshot})
    with _connect(db_path) as conn:
        conn.execute("UPDATE serp_run_journal SET metadata_json=? WHERE run_key=?",
          (json.dumps({"snapshot_id":snapshot_id,"reliability":"unverified_assistant_observation",
                       "snapshot_sync":neon_snapshot,"run_sync":neon_run},ensure_ascii=False),run_key))
    sync_statuses = {str(neon_snapshot.get("status") or "unknown"),
                     str(neon_run.get("status") or "unknown")}
    if "error" in sync_statuses:
        sync_status = {
            "status": "error",
            "reason": "; ".join(
                str(item.get("reason") or item.get("status") or "ошибка")
                for item in (neon_snapshot, neon_run)
                if item.get("status") == "error"
            ),
            "snapshot": neon_snapshot,
            "run": neon_run,
        }
    elif "saved" in sync_statuses:
        sync_status = {"status": "saved", "snapshot": neon_snapshot, "run": neon_run}
    else:
        sync_status = {"status": "not_configured", "snapshot": neon_snapshot, "run": neon_run}
    return {"snapshot_id":snapshot_id,"reliability":"unverified_assistant_observation",
            "local_saved": True, "neon_sync": sync_status}

def _owned_sites_for_target(db_path,business_id,target_id=None):
    with _connect(db_path) as conn: return _owned_sites(conn,business_id,target_id)

def list_all_owned_sites(db_path,business_id):
    """Return every registered business domain, including inactive/paused sites."""
    with _connect(db_path) as conn:
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(serp_business_sites)").fetchall()
        }
        label_column = "label" if "label" in columns else "url AS label"
        rows=conn.execute(
            f"SELECT site_id,url,{label_column} FROM serp_business_sites "
            "WHERE business_id=? ORDER BY site_id",
            (int(business_id),),
        ).fetchall()
    return [
        {
            "site_id": int(row["site_id"]),
            "url": row["url"],
            "label": row["label"] or row["url"],
            "domain": _domain(row["url"]),
        }
        for row in rows
    ]

def is_owned_site_url(db_path,business_id,url,target_id=None):
    """Check against every registered business domain; target_id is kept for compatibility."""
    domain=_domain(url)
    return bool(domain and _owned_match(domain, list_all_owned_sites(db_path,business_id)))

def list_serp_run_journal(db_path,target_id,limit=50):
    ensure_serp_snapshot_schema(db_path)
    with _connect(db_path) as conn:
        rows=conn.execute("SELECT * FROM serp_run_journal WHERE target_id=? ORDER BY started_at DESC LIMIT ?",
          (int(target_id),max(1,min(int(limit),200)))).fetchall()
    out=[]
    for row in rows:
        item=dict(row)
        try: item["metadata"]=json.loads(item.pop("metadata_json") or "{}")
        except (TypeError,ValueError): item["metadata"]={}
        out.append(item)
    return out

def list_serp_snapshots(db_path,target_id,limit=50):
    ensure_serp_snapshot_schema(db_path); out=[]
    with _connect(db_path) as conn:
        headers=conn.execute("SELECT * FROM serp_snapshot_headers WHERE target_id=? ORDER BY captured_at DESC LIMIT ?",
          (int(target_id),max(1,min(int(limit),200)))).fetchall()
        for header in headers:
            item=dict(header)
            try: item["metadata"]=json.loads(item.pop("metadata_json") or "{}")
            except (TypeError,ValueError): item["metadata"]={}
            rows=conn.execute("""SELECT result_type,position,domain,result_url,result_title,snippet,ad_text,
              advertiser,display_url,is_owned,site_id,raw_json FROM serp_snapshot_results
              WHERE snapshot_id=? ORDER BY result_type,position""",(item["snapshot_id"],)).fetchall()
            item["results"]=[dict(r) for r in rows]; out.append(item)
    return out

def list_owned_site_observations(db_path,site_id=None,limit=500):
    ensure_serp_snapshot_schema(db_path)
    where="WHERE o.site_id=?" if site_id is not None else ""
    params=[int(site_id),max(1,min(int(limit),5000))] if site_id is not None else [max(1,min(int(limit),5000))]
    with _connect(db_path) as conn:
        rows=conn.execute(f"""SELECT o.*,s.url AS site_url,s.label AS site_label,b.name AS business_name,
          t.keyword,t.location_name,t.search_engine FROM serp_owned_site_observations o
          JOIN serp_business_sites s ON s.site_id=o.site_id JOIN serp_businesses b ON b.business_id=o.business_id
          JOIN serp_query_targets t ON t.target_id=o.target_id {where} ORDER BY o.checked_at DESC LIMIT ?""",params).fetchall()
    return [dict(r) for r in rows]
