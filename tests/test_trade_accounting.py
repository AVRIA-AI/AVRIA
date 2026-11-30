import asyncio
import tempfile
import unittest
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
