import unittest
from email.message import EmailMessage

from serp_monitor.gmail_delivery import (
    DEFAULT_RECIPIENT,
    _gmail_settings,
    build_gmail_digest,
)


class GmailDeliveryTests(unittest.TestCase):
    def test_default_recipient_is_project_mailbox(self):
        self.assertEqual(DEFAULT_RECIPIENT, "pashor.mail@gmail.com")

    def test_sender_and_recipient_can_be_same(self):
        settings = _gmail_settings({
            "ZMELOV_GMAIL_USER": "pashor.mail@gmail.com",
            "ZMELOV_GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
        })
        self.assertEqual(settings["sender"], "pashor.mail@gmail.com")
        self.assertEqual(settings["recipient"], "pashor.mail@gmail.com")
        self.assertEqual(settings["password"], "abcdefghijklmnop")

    def test_digest_contains_event_and_report_lines(self):
        message = build_gmail_digest(
            "pashor.mail@gmail.com",
            "pashor.mail@gmail.com",
            [{
                "message": "Сайт поднялся с #8 на #4.",
                "payload_json": '{"search_engine":"google","keyword":"ремонт телевизоров","region":"Армавир"}',
            }],
            ["Ежедневный отчёт Змеелова", "Циклов: 2"],
        )
        self.assertIsInstance(message, EmailMessage)
        self.assertEqual(message["From"], message["To"])
        body = message.get_content()
        self.assertIn("Сайт поднялся с #8 на #4.", body)
        self.assertIn("GOOGLE · ремонт телевизоров · Армавир", body)
        self.assertIn("Ежедневный отчёт Змеелова", body)


if __name__ == "__main__":
    unittest.main()
