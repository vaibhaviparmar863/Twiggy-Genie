# Deployment Guide

**Live deployment:** https://twiggy-genie-q81w.onrender.com (deployed from [render.yaml](render.yaml) on Render's free Docker tier; verified `/api/health`, `/`, `/favicon.ico`, `/favicon.svg`, `POST /api/eval/token`, and `POST /mcp`).

> **Cold-start note:** This service runs on Render's free instance, which sleeps after ~15 minutes of inactivity; the first request after idle can take **30–60 seconds**.

## Keep-warm pinger (optional)

`.github/workflows/keepwarm.yml` pings `/api/health` every 10 minutes and fails soft (never turns CI red while waking up). To enable it:

1. In GitHub, open **Settings → Secrets and variables → Actions → Variables**.
2. Add repository variable **`TWIGGY_LIVE_URL`** = `https://twiggy-genie-q81w.onrender.com`.
3. Optionally trigger **Actions → Keep Render Warm → Run workflow** once to verify it succeeds.

Manual alternative (if you prefer an external pinger): point UptimeRobot or `cron-job.org` at `https://twiggy-genie-q81w.onrender.com/api/health` every 10 minutes (`GET`, 60s timeout).

## Required environment variables

| Variable | Value | Notes |
| --- | --- | --- |
| `HOST` | `0.0.0.0` | Required inside containers |
| `PORT` | `8000` | Overridden automatically by Render / Railway / Fly |
| `TWIGGY_DB_PATH` | `/app/data-db/twiggy.db` | Mount a persistent disk at `/app/data-db` if you want orders/users to survive redeploys; otherwise SQLite auto-seeds into `db/twiggy.db` on startup |
| `SIMULATOR_INTERVAL_SECONDS` | `20` | Seconds between automatic order status steps (`0` disables) |
| `GEMINI_API_KEY` (optional) | *(your key)* | Also supports `GROQ_API_KEY`, `OPENROUTER_API_KEY`, or `OPENAI_API_KEY`. Omit to run the deterministic `$0` MCP engine |

## Option A: Local container (`docker compose`)

```bash
docker compose up --build
```

Verify the container serves `/`, `/api/health`, `POST /api/eval/token`, and `POST /mcp`:

```bash
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/

TOKEN=$(curl -fsS -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -fsS -X POST http://127.0.0.1:8000/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_restaurants","arguments":{"limit":2}}}'
```

## Option B: Render (Docker Web Service)

1. Sign in at Render and create a **New → Web Service** connected to `https://github.com/vaibhaviparmar863/Twiggy-Genie`.
2. Select **Environment: Docker** (auto-detects `Dockerfile`).
3. Choose the **Free** instance plan.
4. Set environment variables: `HOST=0.0.0.0`, `SIMULATOR_INTERVAL_SECONDS=20` (and optional LLM key). Render injects `PORT` automatically.
5. Health check path: `/api/health`.
6. Deploy and copy the resulting `https://<service>.onrender.com` URL.

## Option C: Fly.io

```bash
fly launch --no-deploy --dockerfile Dockerfile
fly secrets set HOST=0.0.0.0 SIMULATOR_INTERVAL_SECONDS=20
# Optional: fly volumes create twiggy_data --size 1 && mount at /app/data-db with TWIGGY_DB_PATH=/app/data-db/twiggy.db
fly deploy
```

## Option D: Railway

1. Create a **New Project → Deploy from GitHub repo** (`vaibhaviparmar863/Twiggy-Genie`).
2. Railway detects `Dockerfile` automatically and sets `PORT`.
3. Add `HOST=0.0.0.0` and `SIMULATOR_INTERVAL_SECONDS=20` (plus optional LLM key) under **Variables**.
4. Generate a public domain under **Settings → Networking**.

## Point an MCP client at the deployed URL

Replace `<HOST>` with your deployed origin:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://<HOST>/mcp",
      "headers": {
        "Authorization": "Bearer tgy_eval_YOUR_TOKEN"
      }
    }
  }
}
```
