# NEURO AI — Think. Execute. Deliver.
**Powered by HS AI Solutions**

NEURO AI is an autonomous general-purpose AI agent and digital work environment combining **Vercel** (Frontend + Next.js Server-Side Orchestrator + Clerk Auth) with an **isolated Cloud Computer Worker** (Docker Sandbox + Playwright Chromium + Document/Data Engine + PostgreSQL + Redis).

---

## Feature-to-Endpoint Integration Map

| Feature | Frontend Surface | Vercel API Route | Cloud Worker / Backend Endpoint |
|---|---|---|---|
| **Authentication** | `/sign-in`, `/sign-up` (Clerk) | `GET /api/auth/session` | Clerk `@clerk/nextjs/server` (`auth()`, `currentUser()`) |
| **Autonomous Tasks & Build** | Overview Composer, Split Workspace | `POST /api/tasks` (SSE) | `POST /api/v1/worker/run` + `POST /api/v1/worker/browse` |
| **Approval Gates** | Workspace Approval Buttons | `POST /api/approvals/[id]` | `POST /api/v1/tasks/{id}/approve` |
| **Isolated Terminal** | Workspace `Terminal` Tab | `POST /api/worker/execute` | `POST /api/v1/worker/run` (`neuro-sandbox:latest`) |
| **Cloud Browser** | Workspace `Browser` Tab | `POST /api/worker/browser` | `POST /api/v1/worker/browse` (Playwright Chromium) |
| **Multi-Format Exports** | Workspace `Files` Tab | `POST /api/export` | `POST /api/v1/export-bundle` (`ZIP`, `PPTX`, `PDF`, `DOCX`, `XLSX`, `MD`, `JSON`) |
| **ZIP Import & Modify** | Project Workspace | — | `POST /api/v1/projects/{id}/upload-zip` |
| **Task Pause / Resume** | Task Controls | — | `POST /api/v1/tasks/{id}/pause`, `/resume`, `/cancel` |
| **Health & Telemetry** | System Health | `GET /api/health` | `GET /health`, `GET /api/v1/health` |
| **Local Companion** | Optional Desktop Agent | — | `companion/neuro_companion.py` (`--allow-dir` scoped) |

---

## Deployment & Testing

### Vercel (Frontend + Next.js Backend)
1. Import `25it038-beep/NeuroAgent` with **Root Directory:** `frontend`.
2. Configure environment variables from `.env.example` (`NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY`, `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `NVIDIA_MODEL`, `NEURO_WORKER_URL`, `DATABASE_URL`).

### Cloud Computer Worker (Instabox / Linux VM)
```bash
docker compose up -d
docker build -t neuro-sandbox:latest /data/workspace/neuro/sandbox
cd /data/workspace/neuro/backend && source .venv/bin/activate
python -m pytest -v
```
