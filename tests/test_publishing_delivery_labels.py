from __future__ import annotations

import unittest

from publishing.queue import delivery_status_label


class PublishingDeliveryLabelTests(unittest.TestCase):
    def test_vk_pending_is_manual_not_worker_queue(self):
        self.assertEqual(
            delivery_status_label("vk", "pending"),
            "Ожидает ручной отправки",
        )

    def test_telegram_pending_names_its_worker(self):
        self.assertEqual(
            delivery_status_label("telegram", "pending"),
            "Ожидает внешнего Telegram worker",
        )

    def test_unimplemented_platform_does_not_claim_a_worker_exists(self):
        self.assertEqual(
            delivery_status_label("instagram", "pending"),
            "Обработчик публикации для этой площадки не подключён",
        )

    def test_google_pending_uses_metricool_confirmation_state(self):
        self.assertEqual(
            delivery_status_label("google_business_profile", "pending", metricool_status="scheduled"),
            "Запланировано в Metricool",
        )
        self.assertIn(
            "не подтверждён",
            delivery_status_label("google_business_profile", "pending", metricool_status="unknown"),
        )


if __name__ == "__main__":
    unittest.main()
