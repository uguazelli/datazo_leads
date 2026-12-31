# AGENTS.md

Repository guide for AI coding agents and contributors working in **Datazo**.

## Repository Structure

```text
Datazo/
├── AGENTS.md        # This guide
├── specs/           # Feature and UX specifications (NNN-name.md)
├── ops/             # Datazo Ops local web app (Docker Compose, FastAPI, SQLite, vanilla web UI)
│   ├── app/         # Backend API, SQLite schema, async job runner, 10-step pipeline
│   ├── web/         # Frontend UI (index.html, styles.css, app.js) — no build step
│   ├── tests/       # Unit & E2E pytest suite
│   ├── data/        # Runtime SQLite database (gitignored)
│   ├── credentials/ # Google Service Account JSON (gitignored)
│   └── output/      # Saved CSV exports (gitignored)
├── scripts/         # Standalone Python utilities (apollo_to_odoo.py, clean_leads.py)
├── datazo-leads/    # Local working Apollo CSVs (gitignored — contains PII)
└── datazo-web/      # Separate git repo for the public datazo.io site (gitignored)
```

## Architecture (`ops/`)

- **Runtime:** Single-container Docker Compose (`http://localhost:8084` → container port `8080`) running Python 3.12 + FastAPI + Uvicorn.
- **Database:** SQLite in WAL mode (`ops/data/datazo_ops.db`) with 30-day global caches for checked domains and verified emails, plus a permanent global hard-bounce blacklist.
- **Async jobs:** In-memory `asyncio` task manager (`ops/app/job_runner.py`) streaming live progress over SSE (`/api/batches/{id}/events`). Never hold a SQLite write transaction open across an `await` HTTP call.
- **External APIs:**
  - **OpenRouter** (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`) — homepage ICP qualification.
  - **Reoon Email Verifier** (`REOON_API_KEY`, `REOON_MODE=power`) — primary bulk email verification.
  - **BounceBan** (`BOUNCEBAN_API_KEY`) — optional catch-all verification (per-batch toggle).
  - **Google Sheets** (`GOOGLE_SERVICE_ACCOUNT_FILE`) — optional 3-tab export. Local CSV export to `ops/output/` works with zero credentials.
- **Dry-run mode:** Enabled by default (`DRY_RUN=true`) and toggleable at runtime in the UI so every workflow step can be tested without spending API credits.

## Key Commands

```bash
# Run Datazo Ops (build + start)
cd ops && docker compose up --build

# Restart in background after changes
cd ops && docker compose up -d

# Run automated test suite inside Docker
cd ops && docker compose run --rm datazo-ops pytest -v

# Check frontend JavaScript syntax
node --check ops/web/app.js
```

## Git & Spec Workflow

1. **Never commit secrets or PII:** `ops/.env`, `ops/data/`, `ops/credentials/`, `ops/output/`, `datazo-leads/*.csv`, and `datazo-web/` must stay ignored.
2. **Spec-first on feature branches:** For major feature or UX changes, create a dedicated branch (`feat/NNN-short-name`), write `specs/NNN-short-name.md`, commit the spec first, then implement and verify.
3. **Keep backend contracts compatible:** Don't rename SQLite columns or API enum values (`alive`, `approved`, `verified`, `catch_all_safe`, `delivered`, `reserve`, `bounced`) without updating tests and migration logic.

## UI / UX Standards

- **100% English, plain language:** Write for non-technical operators (including first-time users). Avoid developer jargon (`Steps 1+4+5a`, `MV`, `TTL`, `payload`). Use active-voice, sentence-case buttons that describe what happens (`Import CSV`, `Check websites`, `Verify emails`, `Save list to folder`).
- **Guided step-by-step workspace:** Present the pipeline as a numbered 6-step journey where only one focused step panel is shown at a time, with a clear primary action and inline explanation. Keep secondary/advanced controls (raw logs, Google Sheets, Webhook JSON, buffer size) inside native `<details>` disclosures or dialogs.
- **Intentional design (no templated defaults):** Follow the installed `frontend-design` skill (`~/.agents/skills/frontend-design/SKILL.md`). Avoid ALL-CAPS eyebrow labels above every heading, middle-dot meta strings, spaced em-dash titles, trailing arrows on buttons, and identical heavily shadowed cards. Reserve monospace font strictly for emails, domains, and code/JSON.
- **Browser support & modern web standards:** Target modern evergreen browsers (Chrome, Edge, Safari, Firefox).
  - Use native `<dialog>` with `showModal()`, `overscroll-behavior: contain` on `dialog:modal` and `dialog::backdrop`, `dialog[open]` for display rules, and a `pointerdown`/`pointerup` light-dismiss fallback when `closedBy` is missing.
  - Use native `<details>`/`<summary>` for progressive disclosure.
  - Use top-layer `[popover="hint"]` toggletips (`?` buttons) with Safari `beforetoggle` fallback (`hint` → `auto`) and viewport-aware positioning so help text is never clipped inside tables or scroll containers.
  - Use proper `role="tablist"`, `aria-selected`, and `role="tabpanel"` semantics for step navigation.
