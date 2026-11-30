import hashlib
import hmac
import json
import math
import os
import sqlite3
import time
from urllib.parse import parse_qsl
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

load_dotenv()
BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("AVRIA_DB_PATH", str(BASE / "avria.sqlite3"))).expanduser()
DEV_MODE = os.getenv("DEV_MODE", "false").lower() == "true"

app = FastAPI(title="AVRIA AI Trading API", version="0.2.0")
frontend_origins = [
    origin.strip()
    for origin in os.getenv(
        "AVRIA_FRONTEND_ORIGINS",
        "https://avria-ai.github.io",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Telegram-Init-Data"],
)
STATIC_DIR = BASE / "static"
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(db()) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS accounts (
            user_id TEXT PRIMARY KEY, balance REAL NOT NULL DEFAULT 10000
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL, market TEXT NOT NULL, asset TEXT NOT NULL,
            side TEXT NOT NULL, amount REAL NOT NULL, status TEXT NOT NULL,
            pnl REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            closed_at TEXT
        )""")
        conn.commit()


@app.on_event("startup")
def startup():
    init_db()


def verify_telegram_init_data(init_data: str) -> str:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not bot_token:
        raise HTTPException(503, "Telegram authentication is not configured")

    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        data = dict(pairs)
        if len(data) != len(pairs) or "hash" not in data or "auth_date" not in data:
            raise ValueError("Invalid initData fields")

        received_hash = data.pop("hash")
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected_hash = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hash, received_hash):
            raise ValueError("Invalid initData signature")

        auth_date = int(data["auth_date"])
        now = int(time.time())
        if auth_date > now + 30 or now - auth_date > 86400:
            raise ValueError("Expired initData")

        user = json.loads(data["user"])
        user_id = user.get("id")
        if not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Invalid Telegram user")
        return str(user_id)
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid or expired Telegram authentication")


async def get_user_id(request: Request) -> str:
    # Explicit local-only bypass. Never enable this on a public deployment.
    if DEV_MODE:
        return request.headers.get("X-Demo-User", "demo-user")
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data:
        raise HTTPException(401, "Telegram Mini App authentication is required")
    return verify_telegram_init_data(init_data)


def ensure_account(conn, user_id: str):
    conn.execute("INSERT OR IGNORE INTO accounts(user_id, balance) VALUES(?, 10000)", (user_id,))


class TradeRequest(BaseModel):
    market: str = Field(pattern="^(Cryptocurrency|Forex|Stock Market)$")
    asset: str = Field(min_length=3, max_length=30)
    side: str = Field(pattern="^(BUY|SELL)$")
    amount: float = Field(gt=0, le=10000)


class CloseTradeRequest(BaseModel):
    pnl: float = Field(ge=-10000, le=10000)


@app.get("/")
def home():
    return FileResponse(BASE / "index.html")


@app.get("/api/account")
async def account(request: Request):
    user_id = await get_user_id(request)
    with closing(db()) as conn:
        ensure_account(conn, user_id)
        acc = conn.execute("SELECT balance FROM accounts WHERE user_id=?", (user_id,)).fetchone()
        trades = conn.execute("SELECT status, COUNT(*) n FROM trades WHERE user_id=? GROUP BY status", (user_id,)).fetchall()
        counts = {r["status"]: r["n"] for r in trades}
        open_rows = conn.execute("SELECT COALESCE(SUM(amount),0) total FROM trades WHERE user_id=? AND status='OPEN'", (user_id,)).fetchone()
        pnl = conn.execute("SELECT COALESCE(SUM(pnl),0) total FROM trades WHERE user_id=? AND status='CLOSED'", (user_id,)).fetchone()
        conn.commit()
        return {"balance": acc["balance"], "open": counts.get("OPEN", 0),
                "closed": counts.get("CLOSED", 0), "invested": open_rows["total"],
                "realized_pnl": pnl["total"], "portfolio_value": acc["balance"] + open_rows["total"] + pnl["total"]}


@app.get("/api/trades")
async def list_trades(request: Request):
    user_id = await get_user_id(request)
    with closing(db()) as conn:
        rows = conn.execute("""SELECT id, market, asset, side, amount, status, pnl, created_at, closed_at
                               FROM trades WHERE user_id=? ORDER BY id DESC LIMIT 100""", (user_id,)).fetchall()
        return [dict(r) for r in rows]


@app.post("/api/trades")
async def create_trade(payload: TradeRequest, request: Request):
    user_id = await get_user_id(request)
    with closing(db()) as conn:
        # Lock the balance row before checking and debiting it. This prevents
        # concurrent requests from spending the same demo funds twice.
        conn.execute("BEGIN IMMEDIATE")
        ensure_account(conn, user_id)
        acc = conn.execute(
            "SELECT balance FROM accounts WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if payload.amount > acc["balance"]:
            raise HTTPException(400, "Insufficient demo balance")
        conn.execute(
            "UPDATE accounts SET balance=balance-? WHERE user_id=?",
            (payload.amount, user_id),
        )
        cur = conn.execute(
            """INSERT INTO trades(user_id,market,asset,side,amount,status)
               VALUES(?,?,?,?,?,'OPEN')""",
            (user_id, payload.market, payload.asset, payload.side, payload.amount),
        )
        conn.commit()
        return {"ok": True, "trade_id": cur.lastrowid, "message": "Demo trade opened"}


@app.post("/api/trades/{trade_id}/close")
async def close_trade(trade_id: int, payload: CloseTradeRequest, request: Request):
    user_id = await get_user_id(request)
    with closing(db()) as conn:
        # Serialize close operations so the same position cannot be credited twice.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT amount,status FROM trades WHERE id=? AND user_id=?",
            (trade_id, user_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Trade not found")
        if row["status"] != "OPEN":
            raise HTTPException(400, "Trade is already closed")
        if payload.pnl < -row["amount"]:
            raise HTTPException(400, "Loss cannot exceed the position investment")

        returned = row["amount"] + payload.pnl
        updated = conn.execute(
            """UPDATE trades SET status='CLOSED',pnl=?,closed_at=CURRENT_TIMESTAMP
               WHERE id=? AND user_id=? AND status='OPEN'""",
            (payload.pnl, trade_id, user_id),
        )
        if updated.rowcount != 1:
            raise HTTPException(409, "Trade was already closed")
        conn.execute(
            "UPDATE accounts SET balance=balance+? WHERE user_id=?",
            (returned, user_id),
        )
        conn.commit()
        return {"ok": True, "returned_to_balance": returned}


SUPPORTED_CRYPTO_SYMBOLS = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"}


def calculate_ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Not enough values for EMA")
    multiplier = 2 / (period + 1)
    ema = sum(values[:period]) / period
    for value in values[period:]:
        ema = (value - ema) * multiplier + ema
    return ema


def analyze_crypto_closes(symbol: str, closes: list[float]) -> dict:
    if symbol not in SUPPORTED_CRYPTO_SYMBOLS:
        raise ValueError("Unsupported crypto symbol")
    if len(closes) < 30 or any(
        not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
        for v in closes
    ):
        raise ValueError("At least 30 positive closing prices are required")

    ema_fast = calculate_ema(closes, 9)
    ema_slow = calculate_ema(closes, 21)
    changes = [closes[i] - closes[i - 1] for i in range(len(closes) - 14, len(closes))]
    gains = sum(max(change, 0) for change in changes) / 14
    losses = sum(max(-change, 0) for change in changes) / 14
    if losses == 0:
        rsi = 100.0 if gains > 0 else 50.0
    else:
        rsi = 100 - (100 / (1 + gains / losses))

    momentum = ((closes[-1] / closes[-6]) - 1) * 100
    ema_gap = ((ema_fast / ema_slow) - 1) * 100
    if ema_fast > ema_slow and 50 <= rsi < 70 and momentum > 0:
        signal = "BUY"
        reason = "Short-term trend, RSI and recent momentum are aligned upward."
    elif ema_fast < ema_slow and 30 < rsi <= 50 and momentum < 0:
        signal = "SELL"
        reason = "Short-term trend, RSI and recent momentum are aligned downward."
    else:
        signal = "HOLD"
        reason = "Trend, momentum and RSI do not provide a sufficiently aligned setup."

    alignment = min(100, round(abs(ema_gap) * 1000 + abs(rsi - 50) * 0.8))
    strength = "LOW" if alignment < 20 else "MODERATE" if alignment < 50 else "HIGH"
    return {
        "symbol": symbol,
        "signal": signal,
        "strength": strength,
        "price": round(closes[-1], 8),
        "indicators": {
            "ema_9": round(ema_fast, 8),
            "ema_21": round(ema_slow, 8),
            "rsi_14": round(rsi, 2),
            "momentum_5_candles_pct": round(momentum, 4),
        },
        "reason": reason,
        "method": "EMA(9/21) + RSI(14) + 5-candle momentum rules",
        "disclaimer": "Rule-based educational analysis, not an AI prediction or investment advice.",
    }


@app.get("/api/analysis/crypto/{symbol}")
async def crypto_analysis(symbol: str):
    symbol = symbol.upper()
    if symbol not in SUPPORTED_CRYPTO_SYMBOLS:
        raise HTTPException(404, "Unsupported crypto symbol")
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(
                "https://api.binance.com/api/v3/klines",
                params={"symbol": symbol, "interval": "1m", "limit": 60},
            )
            response.raise_for_status()
            candles = response.json()
        closes = [float(candle[4]) for candle in candles]
        result = analyze_crypto_closes(symbol, closes)
        result["timeframe"] = "1m"
        result["candles_analyzed"] = len(closes)
        result["generated_at"] = int(time.time())
        return result
    except (httpx.HTTPError, ValueError, TypeError, IndexError, KeyError):
        raise HTTPException(502, "Market analysis is temporarily unavailable")


@app.get("/health")
def health():
    return {"status": "ok", "app": "AVRIA", "version": "0.2.0"}
