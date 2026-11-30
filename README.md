# AVRIA
AVRIA AI Trading Platform — demo-only prototype.

## Current components
- `index.html`: browser interface for simulated trades.
- `app.py`: FastAPI backend with SQLite account and trade endpoints.
- `/health`: basic service health check.
- `/api/analysis/crypto/{symbol}`: rule-based crypto market analysis for BTCUSDT, ETHUSDT, SOLUSDT and XRPUSDT using live Binance one-minute candles, EMA(9/21), RSI(14) and short-term momentum.
- `/api/account` and `/api/trades`: account and demo-trade data.
- Demo trade opening and closing use SQLite write transactions to prevent concurrent balance overspending and duplicate credits.
- Telegram Mini App authentication is verified server-side using the signed `initData` payload.
- Automated tests cover trade accounting, per-user account isolation, and Telegram authentication.

## Backend configuration
Set these environment variables in the hosting provider's secret/environment settings:

- `TELEGRAM_BOT_TOKEN`: token for the AVRIA Telegram bot. Keep it secret; never commit it to Git.
- `DEV_MODE=false`: required for public deployment. The default is already false.
- `AVRIA_FRONTEND_ORIGINS`: comma-separated browser origins allowed to call the API. Defaults to `https://avria-ai.github.io`.

The API validates Telegram Mini App `initData` using Telegram's HMAC-SHA-256 procedure, checks the signature and rejects authentication data older than 24 hours. Authenticated requests must send the raw Telegram WebApp `initData` in the `X-Telegram-Init-Data` header.

For local development only, `DEV_MODE=true` enables the `X-Demo-User` header. Do not enable this on a public service.

## Run the backend
Install dependencies from `requirements.txt`, then start:

```bash
uvicorn app:app --host 0.0.0.0 --port 8000
```

The SQLite database defaults to `avria.sqlite3` beside `app.py`; set `AVRIA_DB_PATH` to a mounted persistent path in production (the supplied container defaults to `/data/avria.sqlite3`). The parent directory is created automatically. A persistent volume is mandatory or accounts and trades may be lost when the service is redeployed or restarted.

## Container deployment

A production container is provided in `Dockerfile`. Build it with:

```bash
docker build -t avria-api .
```

Run it with a persistent host directory mounted at `/data`:

```bash
docker run -d --name avria-api -p 8000:8000 \\
  -v avria-data:/data \\
  -e TELEGRAM_BOT_TOKEN="YOUR_BOT_TOKEN" \\
  -e DEV_MODE=false \\
  -e AVRIA_FRONTEND_ORIGINS="https://avria-ai.github.io" \\
  avria-api
```

The container stores SQLite at `/data/avria.sqlite3`. The mounted volume is essential: do not deploy with an ephemeral filesystem if demo accounts and trades must survive restarts. Set the same environment variables in the hosting provider. Keep the Telegram bot token private and never commit it. The `.env.example` file documents the required settings; it contains no real credentials.

## Important current limitations
- This is a simulated-trading prototype. It does not place orders with brokers or exchanges.
- The backend and static GitHub Pages frontend are not yet deployed as one integrated service.
- The frontend still stores demo activity locally in the browser; server-side account synchronization is not yet connected.
- Live crypto quotes are indicative public market data. Forex/stock live quotes and AI-generated signals are not implemented.
- Do not use real funds or treat demo output as investment advice.
