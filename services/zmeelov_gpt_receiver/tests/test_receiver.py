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
        self.assertEqual(receiver._target_key(target), hashlib.sha256("b\\x1fq\\x1fRU\\x1f\\x1fgoogle\\x1f".encode()).hexdigest())

    def test_sql_literal_escapes(self):
        self.assertEqual(receiver._pg_literal("O'Reilly"), "'O''Reilly'")

if __name__ == "__main__":
    unittest.main()
