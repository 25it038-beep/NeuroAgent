# NEURO — Powered by HS AI Solutions
**Tagline:** Intelligence That Builds Possibility.

## Architecture
- **Frontend:** Next.js 15 (TypeScript, Tailwind CSS v4) on `0.0.0.0:3000` (`neuro-frontend.service`)
- **Backend:** Python 3.13 + FastAPI + SQLite (WAL) on `127.0.0.1:8000` (`neuro-backend.service`)
- **Data & Workspaces:** `/data/workspace/neuro/data` & `/data/workspace/neuro/workspaces`

## Configuring External Credentials
Edit `/data/workspace/neuro/.env` (keep `chmod 600`):
- `NVIDIA_API_KEY=` (from https://build.nvidia.com/)
- `NVIDIA_MODEL=meta/llama-3.1-70b-instruct`
- `TELEGRAM_BOT_TOKEN=` and `TELEGRAM_CHAT_ID=` (optional archive)
- `GOOGLE_CLIENT_ID=`, `GOOGLE_CLIENT_SECRET=`, `GOOGLE_REDIRECT_URI=` (optional Drive OAuth)

Then restart the backend:
```bash
sudo systemctl restart neuro-backend.service
```

## Service Management & Tests
```bash
sudo systemctl status neuro-backend.service neuro-frontend.service
sudo journalctl -u neuro-backend.service -n 50 --no-pager
cd /data/workspace/neuro/backend && source .venv/bin/activate && python -m pytest -v
```
