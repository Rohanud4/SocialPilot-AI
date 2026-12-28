# SocialOps AI

SocialOps AI is a dashboard for managing social accounts, publishing content, responding to conversations, and routing consented customer enquiries. The application currently displays the SocialPilot AI name.

## Features

- Instagram, Facebook, and YouTube account connection, publishing, scheduling, and engagement.
- A unified inbox, AI reply generation, per-channel reply controls, human takeover, and moderation workflows.
- Customer contacts, consent records, product interests, leads, complaints, and department routing.
- Meta WhatsApp Cloud API for customer replies and department notifications, with delivery receipts.
- Analytics, audit history, and a local demo with simulated accounts and sample data.

## Architecture

| Area | Location | Stack |
| --- | --- | --- |
| Dashboard | `frontend/src` | Next.js, React, TypeScript, Tailwind CSS |
| API and signed webhooks | `backend/app` | FastAPI, Pydantic, HTTPX |
| Background jobs and AI | `backend/app/workers`, `backend/app/agents` | APScheduler, LangGraph, Gemini, Ollama, local rules and response examples |
| Database | `backend/app/models`, `backend/migrations` | SQLAlchemy, Alembic, SQLite or PostgreSQL |
| Demo and catalogue | `backend/app/services/samples.py`, `backend/data` | Built-in demo records and CSV import |
| Public legal pages | `legal-site` | Standalone static HTML and Vercel configuration |

The browser calls the Next.js `/api/*` proxy. FastAPI stores records and queued jobs in the database, and workers handle publishing, polling, and replies. Use a single backend process per installation so scheduled jobs and polling run in one place.

## Run locally on Windows

Install Python 3.14 and Node.js 22 with npm. Open the project root in VS Code. The commands below use PowerShell.

**Terminal 1 — backend**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — frontend** (start from the project root)

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- -H 127.0.0.1 -p 3000
```

Open [the dashboard](http://127.0.0.1:3000/) and choose **Open local demo**. [Backend health](http://127.0.0.1:8000/health) should report `status: ok` and `demo: true`. Both terminals stay open while the app runs. Press Ctrl+C in each to stop it.

Demo startup creates simulated accounts and sample records when `SAMPLE_DATA=true`. For the optional catalogue and response examples, stop the backend and run the following from `backend` after applying migrations.

```powershell
..\.venv\Scripts\python.exe -m app.services.catalogue_data
```

## Live integrations

Follow [API setup](docs/API_SETUP.md) to create a separate live database, generate local keys, connect provider accounts, and configure HTTPS webhooks. Compose uses the root `.env.example`; for native startup use `backend/.env.example`. [Deployment notes](docs/DEPLOYMENT.md) cover PostgreSQL and hosting.

## Development checks

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest
```

From the project root in another terminal:

```powershell
Set-Location frontend
npm.cmd run check
node --test tests/*.cjs
```

## First collaboration commit

Use the reviewed clean source bundle in a new directory. This Windows workspace already has Git history containing an encrypted backup. Keep that history in the local project and start the collaboration repository with a clean history. See [repository handoff](docs/COLLABORATION.md).
