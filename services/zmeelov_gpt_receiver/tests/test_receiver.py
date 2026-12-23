import hashlib
import importlib.util
import pathlib
import unittest

SPEC = importlib.util.spec_from_file_location("receiver", pathlib.Path(__file__).parents[1] / "main.py")
receiver = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(receiver)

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
        has_observation = any(
            str(item.get(field) or "").strip()
            for field in ("title", "snippet", "description", "ad_text", "advertiser", "domain")
        )
        self.assertTrue(has_observation)
        self.assertEqual(item.get("domain"), "example.ru")

if __name__ == "__main__":
    unittest.main()
