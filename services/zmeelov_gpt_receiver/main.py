"""Authenticated GPT snapshot receiver for Zmeelov (Neon Python Function)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import socket
import ssl
import struct
import uuid
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

MAX_BODY = 2 * 1024 * 1024


def _pg_literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def _domain(url):
    host = (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _has_observed_result(item):
    if not isinstance(item, dict):
        return False
    if str(item.get("url") or "").strip():
        return True
    return any(
        str(item.get(field) or "").strip()
        for field in (
            "title", "snippet", "description", "text", "ad_text",
            "advertiser", "advertiser_name", "display_url", "display_link",
            "display_name", "domain", "name", "link",
        )
    )


def _normalize_snapshot_id(value):
    """Keep provider IDs stable while accepting non-UUID source identifiers."""
    raw = str(value or "").strip()
    if not raw:
        return uuid.uuid4().hex
    try:
        return uuid.UUID(raw).hex
    except (ValueError, TypeError, AttributeError):
        return uuid.uuid5(uuid.NAMESPACE_URL, raw).hex


def _target_key(target):
    fields = (
        str(target.get("business_slug") or ""),
        str(target.get("query") or ""),
        str(target.get("location") or ""),
        str(target.get("country_code") or ""),
        str(target.get("search_engine") or ""),
        str(target.get("language") or ""),
    )
    return hashlib.sha256("\x1f".join(fields).encode()).hexdigest()


def _build_import_metadata(payload):
    """Preserve source provenance and optional raw input without changing SERP tables."""
    source = payload.get("source") or {}
    extra = payload.get("metadata") or {}
    if not isinstance(source, dict):
        raise ValueError("source must be an object")
    if not isinstance(extra, dict):
        raise ValueError("metadata must be an object")
    metadata = dict(extra)
    metadata["collection_method"] = "chatgpt_receiver"
    metadata["reliability"] = "unverified_assistant_observation"
    metadata["source"] = source
    if "raw_snapshot" in payload:
        metadata["raw_snapshot"] = payload.get("raw_snapshot")
    return metadata


class PgWire:
    """Small stdlib-only PostgreSQL SCRAM-SHA-256 client for Neon Function runtime."""
    def __init__(self, dsn):
        self.parts = urlsplit(dsn)
        self.user = unquote(self.parts.username or "")
        self.password = unquote(self.parts.password or "")
        self.host = self.parts.hostname or ""
        self.port = self.parts.port or 5432
        self.database = (self.parts.path or "/neondb").lstrip("/") or "neondb"
        self.sock = None
        self.buf = b""

    def _recv(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise RuntimeError("PostgreSQL connection closed")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def _message(self):
        tag = self._recv(1)
        length = struct.unpack("!I", self._recv(4))[0]
        return tag, self._recv(length - 4)

    def _send(self, tag, payload):
        self.sock.sendall(tag + struct.pack("!I", len(payload) + 4) + payload)

    def connect(self):
        raw = socket.create_connection((self.host, self.port), timeout=12)
        raw.sendall(struct.pack("!II", 8, 80877103))
        if raw.recv(1) != b"S":
            raise RuntimeError("PostgreSQL SSL negotiation failed")
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.host)
        params = b"user\x00" + self.user.encode() + b"\x00database\x00" + self.database.encode() + b"\x00client_encoding\x00UTF8\x00\x00"
        self.sock.sendall(struct.pack("!II", len(params) + 8, 196608) + params)
        tag, payload = self._message()
        if tag != b"R" or struct.unpack("!I", payload[:4])[0] != 10:
            raise RuntimeError("PostgreSQL server did not offer SCRAM-SHA-256")
        mechanisms = payload[4:].split(b"\x00")
        if b"SCRAM-SHA-256" not in mechanisms:
            raise RuntimeError("SCRAM-SHA-256 unavailable")
        nonce = base64.b64encode(secrets.token_bytes(18)).decode().rstrip("=")
        bare = "n=" + self.user.replace("=", "=3D").replace(",", "=2C") + ",r=" + nonce
        first = "n,," + bare
        mech = b"SCRAM-SHA-256\x00"
        first_bytes = first.encode()
        self._send(b"p", mech + struct.pack("!I", len(first_bytes)) + first_bytes)
        tag, payload = self._message()
        if tag != b"R" or struct.unpack("!I", payload[:4])[0] != 11:
            raise RuntimeError("PostgreSQL SCRAM challenge failed")
        server_first = payload[4:].decode()
        attrs = dict(part.split("=", 1) for part in server_first.split(","))
        if not attrs.get("r", "").startswith(nonce):
            raise RuntimeError("Invalid SCRAM server nonce")
        salt = base64.b64decode(attrs["s"])
        iterations = int(attrs["i"])
        salted = hashlib.pbkdf2_hmac("sha256", self.password.encode(), salt, iterations)
        client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
        stored_key = hashlib.sha256(client_key).digest()
        final_without_proof = "c=biws,r=" + attrs["r"]
        auth_message = bare + "," + server_first + "," + final_without_proof
        client_sig = hmac.new(stored_key, auth_message.encode(), hashlib.sha256).digest()
        proof = bytes(a ^ b for a, b in zip(client_key, client_sig))
        server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
        self.server_signature = hmac.new(server_key, auth_message.encode(), hashlib.sha256).digest()
        final = final_without_proof + ",p=" + base64.b64encode(proof).decode()
        self._send(b"p", final.encode())
        while True:
            tag, payload = self._message()
            if tag == b"R":
                code = struct.unpack("!I", payload[:4])[0]
                if code == 12:
                    server_final = dict(part.split("=", 1) for part in payload[4:].decode().split(","))
                    if not hmac.compare_digest(base64.b64decode(server_final.get("v", "")), self.server_signature):
                        raise RuntimeError("SCRAM server signature mismatch")
                elif code != 0:
                    raise RuntimeError("Unexpected PostgreSQL authentication response")
            elif tag == b"Z":
                return self
            elif tag == b"E":
                raise RuntimeError("PostgreSQL startup rejected")

    def query(self, sql):
        self._send(b"Q", sql.encode() + b"\x00")
        error = None
        command_tag = None
        while True:
            tag, payload = self._message()
            if tag == b"E":
                fields = {}
                pos = 0
                while pos < len(payload) and payload[pos] != 0:
                    key = chr(payload[pos]); pos += 1
                    end = payload.index(b"\x00", pos)
                    fields[key] = payload[pos:end].decode(errors="replace")
                    pos = end + 1
                error = fields.get("M", "PostgreSQL query failed")
            elif tag == b"C":
                command_tag = payload.rstrip(b"\x00").decode(errors="replace")
            elif tag == b"Z":
                if error:
                    raise RuntimeError(error)
                return command_tag
    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass


def _persist(payload):
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("Neon DATABASE_URL is unavailable")
    target = payload["target"]
    snapshot = payload["snapshot"]
    organic = list(snapshot.get("organic") or [])
    ads = list(snapshot.get("ads") or [])
    if len(organic) + len(ads) > 500:
        raise ValueError("A snapshot may contain at most 500 results")
    if not target.get("query") or not target.get("location") or not target.get("search_engine"):
        raise ValueError("target must include query, location and search_engine")
    captured = str(snapshot.get("checked_at") or datetime.now(timezone.utc).isoformat())
    sid = _normalize_snapshot_id(snapshot.get("snapshot_id"))
    run_key = uuid.uuid4().hex
    target_key = _target_key(target)
    provider = "chatgpt_assisted"
    import_metadata = _build_import_metadata(payload)
    import_metadata["note"] = "Assistant-assisted observation; not a provider-measured SERP result."
    metadata = json.dumps(import_metadata, ensure_ascii=False, default=str)
    conn = PgWire(dsn).connect()
    try:
        conn.query("BEGIN")
        header_status = conn.query(
            "INSERT INTO public.zmeelov_serp_snapshots "
            "(snapshot_id,target_key,business_slug,query_text,location_name,country_code,search_engine,language,"
            "provider,status,captured_at,http_status,organic_count,ad_count,raw_result_count,reliability,metadata_json) VALUES (" +
            ",".join(map(_pg_literal, [
                sid, target_key, target.get("business_slug", ""), target["query"], target["location"],
                target.get("country_code", ""), target["search_engine"], target.get("language", ""),
                provider, "partial", captured, None, len(organic), len(ads),
                int(snapshot.get("raw_result_count") or len(organic) + len(ads)),
                "unverified_assistant_observation", metadata
            ])) + ") ON CONFLICT (snapshot_id) DO NOTHING"
        )
        if header_status == "INSERT 0 0":
            conn.query("COMMIT")
            return {"ok": True, "duplicate": True, "snapshot_id": sid,
                    "provider": provider, "stored_in": "neon"}
        for kind, items in (("organic", organic), ("ad", ads)):
            for index, item in enumerate(items, 1):
                url = str(item.get("url") or item.get("link") or "").strip()
                domain = _domain(url) if url else _domain(item.get("domain") or "")
                if not _has_observed_result(item):
                    continue
                try:
                    position = int(item.get("position") or index)
                except (TypeError, ValueError):
                    position = index
                title = item.get("title") or item.get("name") or item.get("display_name") or ""
                snippet = item.get("snippet") or item.get("description") or item.get("text") or ""
                ad_text = (
                    item.get("ad_text")
                    or (item.get("text") if kind == "ad" else "")
                    or (item.get("description") if kind == "ad" else "")
                    or ""
                )
                advertiser = item.get("advertiser") or item.get("advertiser_name") or item.get("display_name") or ""
                display_url = item.get("display_url") or item.get("display_link") or domain
                raw = json.dumps(item, ensure_ascii=False, default=str)
                values = [
                    sid, kind, position, domain, url, title, snippet,
                    ad_text, advertiser, display_url, False, "", raw
                ]
                conn.query(
                    "INSERT INTO public.zmeelov_serp_snapshot_results "
                    "(snapshot_id,result_type,position,domain,result_url,result_title,snippet,ad_text,advertiser,"
                    "display_url,is_owned,site_url,raw_json) VALUES (" +
                    ",".join(map(_pg_literal, values)) + ")"
                )
        conn.query(
            "INSERT INTO public.zmeelov_serp_run_journal "
            "(run_key,target_key,business_slug,query_text,location_name,country_code,search_engine,language,"
            "provider,status,started_at,finished_at,duration_ms,http_status,organic_count,ad_count,error_type,"
            "error_message,metadata_json) VALUES (" +
            ",".join(map(_pg_literal, [
                run_key, target_key, target.get("business_slug", ""), target["query"], target["location"],
                target.get("country_code", ""), target["search_engine"], target.get("language", ""),
                provider, "partial", captured, datetime.now(timezone.utc).isoformat(), 0, None,
                len(organic), len(ads), "", "", metadata
            ])) + ")"
        )
        conn.query("COMMIT")
    except Exception:
        try:
            conn.query("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()
    return {"ok": True, "snapshot_id": sid, "run_key": run_key,
            "provider": provider, "reliability": "unverified_assistant_observation",
            "organic_count": len(organic), "ad_count": len(ads), "stored_in": "neon"}


def _log_event(event, **fields):
    """Emit safe structured diagnostics; never include credentials or snapshot payloads."""
    record = {
        "service": "zmeelov-gpt-receiver",
        "event": str(event),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    record.update(fields)
    print(json.dumps(record, ensure_ascii=False, default=str), flush=True)


def _check_database():
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("Neon DATABASE_URL is unavailable")
    conn = PgWire(dsn).connect()
    try:
        return conn.query("SELECT 1")
    finally:
        conn.close()


async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    method = scope.get("method", "GET")
    path = scope.get("path", "/")
    headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}

    async def respond(status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json; charset=utf-8"),
                                (b"content-length", str(len(body)).encode()),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    if method == "GET" and path in ("/", "/health"):
        try:
            _check_database()
            _log_event("health_ok", database="ok")
            await respond(200, {
                "ok": True, "service": "zmeelov-gpt-receiver",
                "region": "Neon production branch", "database": "ok",
            })
        except Exception as exc:
            _log_event("health_failed", database="unavailable",
                       error_type=type(exc).__name__, detail=str(exc)[:160])
            await respond(503, {
                "ok": False, "service": "zmeelov-gpt-receiver",
                "database": "unavailable", "error": type(exc).__name__,
            })
        return

    if method != "POST" or path != "/v1/snapshots":
        await respond(404, {"ok": False, "error": "not_found"})
        return

    request_id = uuid.uuid4().hex[:12]
    expected = os.environ.get("ZMELOV_RECEIVER_TOKEN", "")
    supplied = headers.get("authorization", "")
    if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
        _log_event("snapshot_auth_rejected", request_id=request_id)
        await respond(401, {"ok": False, "error": "unauthorized", "request_id": request_id})
        return

    chunks = []
    size = 0
    while True:
        event = await receive()
        if event["type"] == "http.disconnect":
            _log_event("snapshot_client_disconnected", request_id=request_id)
            return
        chunk = event.get("body", b"")
        size += len(chunk)
        if size > MAX_BODY:
            _log_event("snapshot_payload_too_large", request_id=request_id, body_bytes=size)
            await respond(413, {"ok": False, "error": "payload_too_large", "request_id": request_id})
            return
        chunks.append(chunk)
        if not event.get("more_body"):
            break

    try:
        payload = json.loads(b"".join(chunks))
        if not isinstance(payload, dict) or not isinstance(payload.get("target"), dict) or not isinstance(payload.get("snapshot"), dict):
            raise ValueError("Expected object with target and snapshot")
        result = _persist(payload)
        event_name = "snapshot_duplicate" if result.get("duplicate") else "snapshot_saved"
        _log_event(
            event_name, request_id=request_id,
            snapshot_id=result.get("snapshot_id"),
            organic_count=result.get("organic_count", 0),
            ad_count=result.get("ad_count", 0),
            stored_in=result.get("stored_in", "neon"),
        )
        result["request_id"] = request_id
        await respond(201, result)
    except (ValueError, KeyError, TypeError) as exc:
        _log_event("snapshot_rejected", request_id=request_id,
                   error_type=type(exc).__name__, detail=str(exc)[:160])
        await respond(400, {"ok": False, "error": str(exc)[:240], "request_id": request_id})
    except Exception as exc:
        _log_event("snapshot_storage_failed", request_id=request_id,
                   error_type=type(exc).__name__, detail=str(exc)[:160])
        await respond(503, {
            "ok": False, "error": "storage_unavailable",
            "detail": str(exc)[:160], "request_id": request_id,
        })
