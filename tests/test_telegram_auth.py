import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import app


class TelegramInitDataTests(unittest.TestCase):
    def setUp(self):
        self.bot_token = "123456:test-token-for-unit-tests"
        self.now = 1_700_000_000
        self.env = patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": self.bot_token})
        self.env.start()
        self.clock = patch("app.time.time", return_value=self.now)
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        self.env.stop()

    def make_init_data(self, auth_date=None):
        fields = {
            "auth_date": str(self.now if auth_date is None else auth_date),
            "user": json.dumps({"id": 987654321, "first_name": "AVRIA Test"}, separators=(",", ":")),
        }
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret_key = hmac.new(b"WebAppData", self.bot_token.encode(), hashlib.sha256).digest()
        fields["hash"] = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
        return urlencode(fields)

    def test_accepts_valid_telegram_signature(self):
        self.assertEqual(app.verify_telegram_init_data(self.make_init_data()), "987654321")

    def test_rejects_tampered_user_data(self):
        data = self.make_init_data().replace("987654321", "987654322")
        with self.assertRaises(app.HTTPException) as raised:
            app.verify_telegram_init_data(data)
        self.assertEqual(raised.exception.status_code, 401)

    def test_rejects_expired_init_data(self):
        expired = self.make_init_data(auth_date=self.now - 86401)
        with self.assertRaises(app.HTTPException) as raised:
            app.verify_telegram_init_data(expired)
        self.assertEqual(raised.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
