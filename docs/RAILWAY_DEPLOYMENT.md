# AVRIA backend deployment on Railway

This is the prepared deployment path for the FastAPI backend. It is not yet a live deployment.

## Why Railway is the current candidate

- It can deploy the repository directly from GitHub and detects the root `Dockerfile`.
- A persistent volume can be mounted at `/data`, which is where the container stores `avria.sqlite3`.
- The service receives a `PORT` environment variable; the container entrypoint uses it.
- The `/health` endpoint is ready for Railway's deployment health check.

Official references:
- Pricing and plan limits: https://railway.com/pricing
- Billing and included usage: https://docs.railway.com/pricing/understanding-your-bill
- Persistent volumes: https://docs.railway.com/volumes
- Dockerfile deployment: https://docs.railway.com/builds/dockerfiles
- Health checks: https://docs.railway.com/deployments/healthchecks

## Required service settings

Create one service from the GitHub repository `AVRIA-AI/AVRIA`, branch `main`. Use the repository root and the detected `Dockerfile`.

Set these variables in the Railway service dashboard:

| Variable | Value |
| --- | --- |
| `AVRIA_DB_PATH` | `/data/avria.sqlite3` |
| `DEV_MODE` | `false` |
| `AVRIA_FRONTEND_ORIGINS` | `https://avria-ai.github.io` |
| `TELEGRAM_BOT_TOKEN` | The private token from BotFather; enter it only in Railway's Variables UI |

Attach a persistent volume to this service with mount path `/data`. Do not deploy the backend without this volume: the database contains demo accounts and trade history.

Set the health check path to `/health`. Enable public networking and generate a Railway domain. The container listens on the injected `PORT` and runs the API as the unprivileged `avria` user after preparing the mounted directory.

## Cost and persistence warning

Railway's Free plan includes only $1 of monthly resource usage and services sleep when idle. It is suitable for a limited smoke test, not an always-on Telegram bot. Railway's Hobby plan has a $5 monthly minimum that includes $5 of resource usage; usage above that amount is billed extra. Review the current pricing and usage page before selecting a paid plan.

Do not enter payment details or upgrade a plan without the project owner's explicit approval. Do not rely on a trial volume for long-term data retention.

## Release gate

After deployment, verify:

1. `https://<generated-domain>/health` returns HTTP 200 and `{"status":"ok","app":"AVRIA","version":"0.2.0"}`.
2. `/api/analysis/crypto/BTCUSDT` returns a current rule-based analysis.
3. The persistent volume remains attached at `/data` after a redeploy.
4. Telegram authentication rejects missing or invalid `X-Telegram-Init-Data`.
5. The Mini App frontend is connected to the deployed API before inviting users.

## Current limitations

The public GitHub Pages interface still uses browser-local demo storage. It is not yet synchronized with this backend. The API is not yet a production trading system and does not send orders to brokers or exchanges. Complete frontend integration and Telegram Mini App configuration are separate release tasks.
