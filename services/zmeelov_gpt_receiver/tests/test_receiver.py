import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("receiver", pathlib.Path(__file__).parents[1] / "main.py")
receiver = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(receiver)



def call_asgi(method, path, *, headers=(), body=b""):
    sent = []
    events = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        return events.pop(0) if events else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(receiver.app(
        {"type": "http", "method": method, "path": path, "headers": list(headers)},
        receive, send,
    ))
    status = sent[0]["status"]
    payload = json.loads(sent[1]["body"].decode("utf-8"))
    return status, payload


class ReceiverUnitTests(unittest.TestCase):
    def test_domain_normalization(self):
        self.assertEqual(receiver._domain("https://www.example.com/a"), "example.com")

    def test_target_key_is_stable(self):
        target = {"business_slug":"b","query":"q","location":"RU","search_engine":"google"}
        self.assertEqual(receiver._target_key(target), hashlib.sha256("b\x1fq\x1fRU\x1f\x1fgoogle\x1f".encode()).hexdigest())

    def test_sql_literal_escapes(self):
        self.assertEqual(receiver._pg_literal("O'Reilly"), "'O''Reilly'")

    def test_import_metadata_preserves_source_and_raw_snapshot(self):
        payload = {
            "source": {
                "name": "Yandex",
                "type": "screenshot",
                "url": "https://yandex.ru/search/",
            },
            "metadata": {"region_id": "10987", "device": "desktop"},
            "raw_snapshot": {"organic": [{"position": 1, "url": "https://example.ru"}]},
        }
        metadata = receiver._build_import_metadata(payload)
        self.assertEqual(metadata["source"]["name"], "Yandex")
        self.assertEqual(metadata["source"]["type"], "screenshot")
        self.assertEqual(metadata["region_id"], "10987")
        self.assertEqual(metadata["raw_snapshot"]["organic"][0]["position"], 1)
        self.assertEqual(metadata["reliability"], "unverified_assistant_observation")

    def test_import_metadata_rejects_non_object_source(self):
        with self.assertRaises(ValueError):
            receiver._build_import_metadata({"source": "Yandex"})

    def test_screenshot_results_without_urls_are_not_discarded(self):
        item = {"position": 3, "title": "Local repair shop", "domain": "example.ru"}
        self.assertTrue(receiver._has_observed_result(item))
        self.assertTrue(receiver._has_observed_result({"description": "Visible screenshot text"}))
        self.assertTrue(receiver._has_observed_result({"text": "Visible ad text"}))
        self.assertTrue(receiver._has_observed_result({"link": "https://example.ru"}))
        self.assertTrue(receiver._has_observed_result({"advertiser_name": "Advertiser"}))
        self.assertFalse(receiver._has_observed_result({"position": 4}))

    def test_openapi_accepts_screenshot_rows_without_destination_urls(self):
        schema = (pathlib.Path(__file__).parents[1] / "openapi.yaml").read_text(encoding="utf-8")
        organic = schema.split("    SearchResult:", 1)[1].split("    AdResult:", 1)[0]
        ads = schema.split("    AdResult:", 1)[1].split("    ImportResult:", 1)[0]
        for block in (organic, ads):
            self.assertNotIn("required: [position, url]", block)
            self.assertIn("domain:", block)
            self.assertIn("description:", block)
            self.assertIn("text:", block)


    def test_health_checks_database_instead_of_reporting_runtime_only(self):
        class FakePgWire:
            def __init__(self, dsn):
                self.dsn = dsn
                self.closed = False

            def connect(self):
                return self

            def query(self, sql):
                self.assert_query = sql
                return "SELECT 1"

            def close(self):
                self.closed = True

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://test/test"}):
            with patch.object(receiver, "PgWire", FakePgWire):
                status, payload = call_asgi("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["database"], "ok")

    def test_health_returns_503_when_database_is_unavailable(self):
        class BrokenPgWire:
            def __init__(self, dsn):
                pass

            def connect(self):
                raise RuntimeError("database unavailable")

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://test/test"}):
            with patch.object(receiver, "PgWire", BrokenPgWire):
                status, payload = call_asgi("GET", "/health")
        self.assertEqual(status, 503)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["database"], "unavailable")

    def test_post_rejects_missing_bearer_token_with_request_id(self):
        with patch.dict(os.environ, {"ZMELOV_RECEIVER_TOKEN": "secret-test"}):
            status, payload = call_asgi("POST", "/v1/snapshots", body=b"{}")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")
        self.assertTrue(payload["request_id"])

    def test_post_reports_success_and_emits_safe_event(self):
        payload = {
            "target": {"query": "q", "location": "Armavir", "search_engine": "yandex"},
            "snapshot": {"organic": [{"title": "Observed result"}], "ads": []},
        }
        expected = {
            "ok": True, "snapshot_id": "test-snapshot", "organic_count": 1,
            "ad_count": 0, "stored_in": "neon",
        }
        output = io.StringIO()
        with patch.dict(os.environ, {"ZMELOV_RECEIVER_TOKEN": "secret-test"}):
            with patch.object(receiver, "_persist", return_value=dict(expected)):
                with contextlib.redirect_stdout(output):
                    status, result = call_asgi(
                        "POST", "/v1/snapshots",
                        headers=[(b"authorization", b"Bearer secret-test")],
                        body=json.dumps(payload).encode(),
                    )
        self.assertEqual(status, 201)
        self.assertEqual(result["snapshot_id"], "test-snapshot")
        self.assertTrue(result["request_id"])
        self.assertIn('"event": "snapshot_saved"', output.getvalue())
        self.assertNotIn("secret-test", output.getvalue())
        self.assertNotIn("Armavir", output.getvalue())

    def test_persist_writes_header_results_and_run_in_one_transaction(self):
        class RecordingPgWire:
            instances = []

            def __init__(self, dsn):
                self.queries = []
                self.closed = False
                self.instances.append(self)

            def connect(self):
                return self

            def query(self, sql):
                self.queries.append(sql)
                if sql.startswith("INSERT INTO public.zmeelov_serp_snapshots"):
                    return "INSERT 0 1"
                return "INSERT 0 1"

            def close(self):
                self.closed = True

        payload = {
            "target": {
                "business_slug": "armavirtele-remont",
                "query": "ремонт телевизоров Армавир",
                "location": "Армавир",
                "country_code": "RU",
                "search_engine": "yandex",
                "language": "ru",
            },
            "source": {"name": "Yandex", "type": "screenshot"},
            "snapshot": {
                "organic": [{"position": 1, "title": "Observed result"}],
                "ads": [{"position": 1, "text": "Observed ad"}],
            },
        }
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://test/test"}):
            with patch.object(receiver, "PgWire", RecordingPgWire):
                result = receiver._persist(payload)
        wire = RecordingPgWire.instances[-1]
        sql = "\\n".join(wire.queries)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "chatgpt_assisted")
        self.assertEqual(result["organic_count"], 1)
        self.assertEqual(result["ad_count"], 1)
        self.assertIn("INSERT INTO public.zmeelov_serp_snapshots", sql)
        self.assertIn("INSERT INTO public.zmeelov_serp_snapshot_results", sql)
        self.assertIn("INSERT INTO public.zmeelov_serp_run_journal", sql)
        self.assertIn("COMMIT", wire.queries)
        self.assertEqual(wire.queries[-1], "COMMIT")
        self.assertTrue(wire.closed)

    def test_non_uuid_snapshot_ids_are_normalized_deterministically(self):
        first = receiver._normalize_snapshot_id("xmlstock:20261223:armavir:query")
        second = receiver._normalize_snapshot_id("xmlstock:20261223:armavir:query")
        self.assertEqual(first, second)
        self.assertEqual(len(first), 32)
        self.assertNotEqual(first, receiver._normalize_snapshot_id("xmlstock:other"))

    def test_persist_accepts_non_uuid_provider_snapshot_id(self):
        class RecordingPgWire:
            def __init__(self, dsn):
                self.queries = []

            def connect(self):
                return self

            def query(self, sql):
                self.queries.append(sql)
                return "INSERT 0 1"

            def close(self):
                pass

        payload = {
            "target": {"query": "q", "location": "Armavir", "search_engine": "yandex"},
            "snapshot": {
                "snapshot_id": "provider-id:2026-12-23",
                "organic": [{"name": "Observed result", "link": "https://example.ru"}],
                "ads": [],
            },
        }
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://test/test"}):
            with patch.object(receiver, "PgWire", RecordingPgWire):
                result = receiver._persist(payload)
        self.assertEqual(
            result["snapshot_id"],
            receiver._normalize_snapshot_id("provider-id:2026-12-23"),
        )
        self.assertEqual(result["organic_count"], 1)

    def test_openapi_accepts_common_universal_result_fields(self):
        schema = (pathlib.Path(__file__).parents[1] / "openapi.yaml").read_text(encoding="utf-8")
        organic = schema.split("    SearchResult:", 1)[1].split("    AdResult:", 1)[0]
        ads = schema.split("    AdResult:", 1)[1].split("    ImportResult:", 1)[0]
        self.assertIn("name:", organic)
        self.assertIn("link:", organic)
        self.assertIn("display_name:", organic)
        self.assertIn("advertiser_name:", ads)
        self.assertIn("display_link:", ads)
        self.assertNotIn("format: uuid", schema.split("    snapshot:", 1)[1].split("    SearchResult:", 1)[0])

if __name__ == "__main__":
    unittest.main()
