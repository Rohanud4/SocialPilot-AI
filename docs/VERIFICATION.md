# Verification report · 16 December 2026

## Integration update

After the initial build, the account dashboard, OAuth discovery, bounded imports, YouTube polling, consent protections, private reply handling, publishing metadata and durable signed webhook processing were added or extended. The second migration was applied to SQLite. The updated production build and TypeScript validation succeeded. Alembic detected no outstanding model changes. The latest run passed 71 tests in 44.67 seconds. Provider behavior was mocked. The local account checker reported missing OAuth client credentials for all three platforms. Live grants and provider delivery are unverified. Browser verification showed separate Instagram, Facebook, YouTube and WhatsApp cards marked Simulated. The [connection guide](CONNECT.md) contains provider setup and the current limits.

The restricted Cloudflare gateway returned HTTP 200 on /ready, 403 for an unsigned Meta request, and 404 for /workspace and /auth/login. A fresh isolated database in live mode rejected a blank password, displayed no accounts, kept all write permissions off and returned 409 for the three missing OAuth clients. Completing the Meta subscription challenge and OAuth still requires owner configuration.

## Initial build

- Installed backend and frontend dependencies. Generated and applied the Alembic initial migration to SQLite. Alembic check found no outstanding model changes. The schema contains 22 application tables.
- Ran pytest with isolated SQLite, mocked provider calls and deterministic classification. **48 passed in 20.32 seconds** on the final run. Ruff undefined-name and unused-import checks passed. The production Next build completed with TypeScript validation.
- Checked Compose syntax with docker compose config --no-env-resolution --quiet and temporary validation values. No container was started. Docker Desktop's Linux engine was unavailable.
- Verified dashboard sign-in, overview charts, a Hinglish sales inquiry, private contact submission, returning customer complaint and duplicate suppression through browser controls. Corrected over-masking of IDs in previews.
- A test import-order problem reset the synthetic database during development. Configuration now runs from tests/conftest.py before imports, and the reset fixture refuses any engine outside its temporary path. The demo was reseeded in backend/socialpilot.db. The earlier ignored demo.db is unused.
- Started the compiled frontend and backend on local loopback. Dashboard and Swagger returned HTTP 200. Replayed the sales, DM and complaint journey through the Next proxy on the restored database. The repeated fourth event did not create an additional record. Verified three distinct acceptance events, LD-000068, CP-000069, 69 total synthetic leads including 67 seeded records, and zero accepted WhatsApp notifications. The account is limited to one session. Sign in again with Open local demo if prompted.

## Outstanding checks

No live Meta, Instagram, YouTube or WhatsApp action was attempted. No Gemini or Qwen response was verified. The rules engine and LangGraph ran locally. PostgreSQL, Supabase, Docker runtime, hosted frontend and provider permissions remain unverified. The app has no production security or performance certification. Review the deployment guide and architecture boundaries before any real customer use. No public repository or hosted release was created.
