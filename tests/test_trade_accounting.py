import asyncio
import hashlib
import hmac
import json
import os
import time
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

import app as avria


class TradeAccountingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.sqlite3"
        self.db_patch = patch.object(avria, "DB_PATH", self.db_path)
        self.dev_patch = patch.object(avria, "DEV_MODE", True)
        self.db_patch.start()
        self.dev_patch.start()
        avria.init_db()
        self.request = Request({
            "type": "http",
            "method": "POST",
            "path": "/test",
            "headers": [(b"x-demo-user", b"test-user")],
            "query_string": b"",
            "server": ("testserver", 80),
            "client": ("testclient", 12345),
            "scheme": "http",
        })

    def tearDown(self):
        self.dev_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_loss_cannot_exceed_position_and_trade_stays_open(self):
        async def scenario():
            opened = await avria.create_trade(
                avria.TradeRequest(
                    market="Cryptocurrency",
                    asset="BTC / USDT",
                    side="BUY",
                    amount=100,
                ),
                self.request,
            )
            with self.assertRaises(HTTPException) as error:
                await avria.close_trade(
                    opened["trade_id"],
                    avria.CloseTradeRequest(pnl=-101),
                    self.request,
                )
            self.assertEqual(error.exception.status_code, 400)
            account = await avria.account(self.request)
            self.assertEqual(account["balance"], 9900)
            trades = await avria.list_trades(self.request)
            self.assertEqual(trades[0]["status"], "OPEN")

        asyncio.run(scenario())

    def test_valid_close_credits_balance_once(self):
        async def scenario():
            opened = await avria.create_trade(
                avria.TradeRequest(
                    market="Cryptocurrency",
                    asset="BTC / USDT",
                    side="BUY",
                    amount=100,
                ),
                self.request,
            )
            result = await avria.close_trade(
                opened["trade_id"],
                avria.CloseTradeRequest(pnl=-25),
                self.request,
            )
            self.assertEqual(result["returned_to_balance"], 75)
            account = await avria.account(self.request)
            self.assertEqual(account["balance"], 9975)
            with self.assertRaises(HTTPException) as error:
                await avria.close_trade(
                    opened["trade_id"],
                    avria.CloseTradeRequest(pnl=10),
                    self.request,
                )
            self.assertEqual(error.exception.status_code, 400)
            account_after_retry = await avria.account(self.request)
            self.assertEqual(account_after_retry["balance"], 9975)

        asyncio.run(scenario())


    def test_overspending_does_not_create_trade_or_change_balance(self):
        async def scenario():
            await avria.create_trade(
                avria.TradeRequest(
                    market="Cryptocurrency",
                    asset="BTC / USDT",
                    side="BUY",
                    amount=10000,
                ),
                self.request,
            )
            with self.assertRaises(HTTPException) as error:
                await avria.create_trade(
                    avria.TradeRequest(
                        market="Cryptocurrency",
                        asset="BTC / USDT",
                        side="BUY",
                        amount=1,
                    ),
                    self.request,
                )
            self.assertEqual(error.exception.status_code, 400)
            account = await avria.account(self.request)
            self.assertEqual(account["balance"], 0)
            trades = await avria.list_trades(self.request)
            self.assertEqual(len(trades), 1)

        asyncio.run(scenario())

    def test_accounts_are_isolated_by_user(self):
        async def scenario():
            await avria.create_trade(
                avria.TradeRequest(
                    market="Cryptocurrency",
                    asset="BTC / USDT",
                    side="BUY",
                    amount=250,
                ),
                self.request,
            )
            other_request = Request({
                "type": "http",
                "method": "GET",
                "path": "/test",
                "headers": [(b"x-demo-user", b"another-user")],
                "query_string": b"",
                "server": ("testserver", 80),
                "client": ("testclient", 12345),
                "scheme": "http",
            })
            other_account = await avria.account(other_request)
            self.assertEqual(other_account["balance"], 10000)
            self.assertEqual(other_account["open"], 0)

        asyncio.run(scenario())


class TelegramAuthenticationTests(unittest.TestCase):
    def make_init_data(self, token, auth_date=None):
        values = {
            "auth_date": str(auth_date or int(time.time())),
            "query_id": "AAExampleQuery",
            "user": json.dumps({"id": 123456789, "first_name": "AVRIA Test"}, separators=(",", ":")),
        }
        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(values.items())
        )
        secret_key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        values["hash"] = hmac.new(
            secret_key, check_string.encode(), hashlib.sha256
        ).hexdigest()
        return urlencode(values)

    def test_valid_signed_telegram_init_data(self):
        token = "123456:TEST_TOKEN"
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": token}):
            user_id = avria.verify_telegram_init_data(self.make_init_data(token))
        self.assertEqual(user_id, "123456789")

    def test_tampered_telegram_init_data_is_rejected(self):
        token = "123456:TEST_TOKEN"
        init_data = self.make_init_data(token).replace("first_name", "last_name")
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": token}):
            with self.assertRaises(HTTPException) as error:
                avria.verify_telegram_init_data(init_data)
        self.assertEqual(error.exception.status_code, 401)

    def test_expired_telegram_init_data_is_rejected(self):
        token = "123456:TEST_TOKEN"
        old_date = int(time.time()) - 86401
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": token}):
            with self.assertRaises(HTTPException) as error:
                avria.verify_telegram_init_data(
                    self.make_init_data(token, auth_date=old_date)
                )
        self.assertEqual(error.exception.status_code, 401)


class TechnicalAnalysisTests(unittest.TestCase):
    def test_analysis_returns_documented_indicators_and_safe_signal(self):
        closes = [
            100 + index * 0.12 + ((index % 5) - 2) * 0.18
            for index in range(60)
        ]
        result = avria.analyze_crypto_closes("BTCUSDT", closes)
        self.assertIn(result["signal"], {"BUY", "SELL", "HOLD"})
        self.assertIn(result["strength"], {"LOW", "MODERATE", "HIGH"})
        self.assertEqual(result["symbol"], "BTCUSDT")
        self.assertEqual(result["price"], round(closes[-1], 8))
        self.assertIn("ema_9", result["indicators"])
        self.assertIn("ema_21", result["indicators"])
        self.assertIn("rsi_14", result["indicators"])
        self.assertIn("momentum_5_candles_pct", result["indicators"])
        self.assertIn("not an AI prediction", result["disclaimer"])

    def test_analysis_rejects_unsupported_symbol(self):
        with self.assertRaises(ValueError):
            avria.analyze_crypto_closes("DOGEUSDT", [100.0] * 60)

    def test_analysis_requires_enough_positive_prices(self):
        with self.assertRaises(ValueError):
            avria.analyze_crypto_closes("BTCUSDT", [100.0] * 20)
        with self.assertRaises(ValueError):
            avria.analyze_crypto_closes("BTCUSDT", [100.0] * 59 + [0.0])
        with self.assertRaises(ValueError):
            avria.analyze_crypto_closes("BTCUSDT", [100.0] * 59 + [float("nan")])
        with self.assertRaises(ValueError):
            avria.analyze_crypto_closes("BTCUSDT", [100.0] * 59 + [float("inf")])


class BackendDeploymentTests(unittest.TestCase):
    def test_database_creates_configured_persistent_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            configured_path = Path(temp_dir) / "persistent" / "nested" / "avria.sqlite3"
            with patch.object(avria, "DB_PATH", configured_path):
                with avria.db() as connection:
                    connection.execute("CREATE TABLE deployment_probe (id INTEGER)")
                self.assertTrue(configured_path.is_file())

    def test_crypto_analysis_endpoint_uses_market_candles(self):
        closes = [100 + index * 0.2 for index in range(60)]
        candles = [[0, "0", "0", "0", str(value), "0"] for value in closes]

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return candles

        class FakeAsyncClient:
            def __init__(self, timeout):
                self.timeout = timeout

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return False

            async def get(self, url, params):
                self.url = url
                self.params = params
                return FakeResponse()

        async def scenario():
            with patch.object(avria.httpx, "AsyncClient", FakeAsyncClient):
                result = await avria.crypto_analysis("btcusdt")
            self.assertEqual(result["symbol"], "BTCUSDT")
            self.assertEqual(result["candles_analyzed"], 60)
            self.assertEqual(result["timeframe"], "1m")
            self.assertIn(result["signal"], {"BUY", "SELL", "HOLD"})

        asyncio.run(scenario())

    def test_crypto_analysis_endpoint_rejects_unknown_symbol(self):
        async def scenario():
            with self.assertRaises(HTTPException) as error:
                await avria.crypto_analysis("DOGEUSDT")
            self.assertEqual(error.exception.status_code, 404)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
