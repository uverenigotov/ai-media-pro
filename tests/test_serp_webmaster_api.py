from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from serp_monitor.webmaster_api import (
    YandexWebmasterClient,
    YandexWebmasterConfig,
)


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode("utf-8")


class YandexWebmasterClientTests(unittest.TestCase):
    @patch("serp_monitor.webmaster_api.urlopen")
    def test_get_user_and_hosts(self, mocked):
        mocked.side_effect = [
            _Response({"user_id": 123}),
            _Response({"hosts": [{"host_id": "https:example.ru:443", "ascii_host_url": "https://example.ru/"}]}),
        ]
        client = YandexWebmasterClient(YandexWebmasterConfig("test-token"))
        user = client.get_user()
        hosts = client.get_hosts(user["user_id"])
        self.assertEqual(user["user_id"], 123)
        self.assertEqual(hosts[0]["host_id"], "https:example.ru:443")
        self.assertEqual(mocked.call_args_list[0].args[0].method, "GET")
        self.assertEqual(mocked.call_args_list[0].args[0].get_header("Authorization"), "OAuth test-token")

    def test_find_host_id_matches_hostname_without_path(self):
        hosts = [
            {"host_id": "https:armavirteleremont.github.io:443",
             "ascii_host_url": "https://armavirteleremont.github.io/",
             "verified": False},
            {"host_id": "https:other.example:443",
             "ascii_host_url": "https://other.example/",
             "verified": True},
        ]
        host = YandexWebmasterClient.find_host(
            hosts, "https://armavirteleremont.github.io/remontledtv/"
        )
        self.assertIsNotNone(host)
        self.assertFalse(host["verified"])
        self.assertEqual(
            YandexWebmasterClient.find_host_id(
                hosts, "https://armavirteleremont.github.io/remontledtv/"
            ),
            "https:armavirteleremont.github.io:443",
        )

    @patch("serp_monitor.webmaster_api.urlopen")
    def test_popular_queries_and_query_analytics_use_read_requests(self, mocked):
        mocked.side_effect = [
            _Response({"queries": [{"query_text": "ремонт телевизоров"}]}),
            _Response({"queries": [{"query_text": "ремонт телевизоров", "url": "/"}]}),
        ]
        client = YandexWebmasterClient(YandexWebmasterConfig("test-token"))
        popular = client.get_popular_search_queries(
            "123", "https:example.ru:443", order_by="TOTAL_SHOWS",
            query_indicator="TOTAL_SHOWS", limit=50,
        )
        detailed = client.get_query_analytics(
            "123", "https:example.ru:443", limit=50, text_indicator="QUERY",
        )
        self.assertEqual(popular["queries"][0]["query_text"], "ремонт телевизоров")
        self.assertEqual(detailed["queries"][0]["url"], "/")
        self.assertEqual(mocked.call_args_list[0].args[0].method, "GET")
        self.assertEqual(mocked.call_args_list[1].args[0].method, "POST")
        body = json.loads(mocked.call_args_list[1].args[0].data.decode("utf-8"))
        self.assertEqual(body["text_indicator"], "QUERY")

    def test_rejects_invalid_host_query_parameters(self):
        client = YandexWebmasterClient(YandexWebmasterConfig("test-token"))
        with self.assertRaisesRegex(ValueError, "Сортировка"):
            client.get_popular_search_queries(
                "123", "https:example.ru:443", order_by="COST"
            )


if __name__ == "__main__":
    unittest.main()
