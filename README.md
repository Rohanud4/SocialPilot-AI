# SocialPilot AI

**[Connect Instagram, Facebook and YouTube](docs/CONNECT.md)** · [Integration checklist](docs/INTEGRATIONS.md). Account credentials belong in backend/.env. The setup panel shows callback URLs without secrets. Live outbound writes default to disabled.

A local social publishing and customer engagement workspace. Start with [the manager walkthrough](docs/DEMO.md). The default profile uses a real database and LangGraph. Social networks, outbound replies and WhatsApp delivery are simulated. The **Rules** indicator means the language model is offline. No paid service is needed for that profile.

## Run on Windows

Install [Python](https://www.python.org/downloads/windows/) 3.13 or 3.14 with the PATH option, [Node.js](https://nodejs.org/en/download) 22 LTS and [Git](https://git-scm.com/download/win). Reopen PowerShell in the repository root. The prepared checkout already has the virtual environment, dependencies and Next build. For a fresh checkout run these commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
npm.cmd ci --prefix frontend
```

The simple start command migrates SQLite, runs the backend on loopback and starts Next in development mode. Stop with Ctrl+C. Check api.log for startup errors. Stop existing listeners before starting another copy.

```powershell
.\scripts\start.ps1
```

Alternatively use two terminals at the repository root. The second set runs the compiled frontend.

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```powershell
Set-Location frontend
npm.cmd run build
npm.cmd start -- -H 127.0.0.1
```

On Linux or macOS use python3 -m venv .venv, source .venv/bin/activate, python -m pip install -r backend/requirements.txt and npm ci --prefix frontend. Use python and npm for the same migration, build and launch commands.

Open [the app](http://localhost:3000) and choose **Open local demo**. [Swagger](http://localhost:8000/docs) and [health](http://localhost:8000/health) run separately. Allow time for first-run synthetic history. Never expose the passwordless profile through a tunnel or public host. Set SAMPLE_DATA=false before the first startup of an empty database to skip historical examples. Demo accounts and products still seed. The local database is backend/socialpilot.db. Keep backend/local.key with its backups. Changing the key makes saved secrets unreadable.

## Configuration and deployment

No .env is needed for the demo. To generate a new ignored .env with random local keys and a Compose password, run the following once. It refuses to overwrite a file and preserves an existing local.key. Restart after edits.

```powershell
.\.venv\Scripts\python.exe scripts/configure.py
```

For Compose install [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/), start the Linux engine, generate .env as above and run `docker compose up --build`. Compose uses a dedicated PostgreSQL volume and backend upload volume. Use `docker compose down` to stop. Local and container databases are separate. Keep the generated PostgreSQL password URL-safe. On a container use host.docker.internal instead of localhost for a host Ollama instance on Docker Desktop.

- [Provider credentials, deployment and costs](docs/DEPLOYMENT.md)
- [Architecture, storage and production gaps](docs/ARCHITECTURE.md)
- [API and Postman](docs/API.md)
- [Implementation checklist](PLAN.md)

## Checks

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q
..\.venv\Scripts\python.exe -m alembic check
..\.venv\Scripts\python.exe -m ruff check app tests --select F
Set-Location ..\frontend
npm.cmd run check
npm.cmd run build
```

Tests use temporary SQLite, local rules and mocked provider calls. Test fixtures check the engine path before recreating any tables. requirements.lock records the Windows environment. The cross-platform installation uses requirements.txt. The release checks and remaining work are in [the verification report](docs/VERIFICATION.md).
