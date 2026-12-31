# Datazo Ops — VPS & Cloudflare Deployment Spec (`ops.datazo.io`)

> **Branch target:** `feat/deploy-ops-vps` (branched from `main` in `/Users/uguazelli/Documents/Projects/Datazo`)
> **Public URL:** `https://ops.datazo.io`
> **Health check:** `https://ops.datazo.io/healthz` (unauthenticated; checks Postgres `SELECT 1`)

---

## 1. Current Environment Findings

### VPS (`VeriServer`)
- SSH alias in `~/.ssh/config`: `VeriServer` (`155.117.45.162`, user `administrator`).
- Hosts Docker services connected to the remotely managed Cloudflare Tunnel `prod-veridata`.

### Cloudflare (`veridata` account)
- **Account ID:** `c00291d7de1ac0ac5ceba0410abbb669`
- **Zone:** `datazo.io` (`6dc9ec39d4876186fb7049fe4ad30c5c`, status `active`, SSL mode `full`)
- **Existing DNS records for `ops.datazo.io`:** None (no conflicts).
- **Existing Healthy Tunnel:** `prod-veridata` (`fdc390fe-0006-4579-bb96-2a34f4187e6d`, config version `87`, origin IP `155.117.45.162`, status `healthy`).
  - Current ingress routes:
    - `crm.veridatapro.com` → `http://172.17.0.1:3000`
    - `oddo.veridatapro.com` → `http://odoo-learning:8069`
    - `erp.veridatapro.com` → `http://odoo-learning:8069`
    - `hermes.veridatapro.com` → `http://hermes:9120`
    - `openclaw.veridatapro.com` → `http://openclaw:18789`
    - `n8n.veridatapro.com` → `http://n8n:5678`
    - Fallback: `http_status:404`
  - Port `8084` / service `datazo-ops` has no conflicts with existing ingress rules.

### Local `ops/` State
- Stack: Docker Compose (`db` Postgres 16 + `datazo-ops` FastAPI + `db-backup` daily `pg_dump`).
- `ops/.env` currently uses the legacy SQLite layout (`DATA_DIR=/app/data`, `DRY_RUN=true`) and is missing:
  - `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
  - `APP_BIND_HOST`, `APP_PORT`
  - `BASIC_AUTH_USER`, `BASIC_AUTH_PASSWORD`
  - Optional: `SEARCHAPI_API_KEY`, `META_AD_LIBRARY_TOKEN`

---

## 2. Architecture & Networking Plan

```text
Internet
  └── https://ops.datazo.io (Cloudflare Proxy, SSL Full)
        └── CNAME ops.datazo.io → fdc390fe-0006-4579-bb96-2a34f4187e6d.cfargotunnel.com
              └── Cloudflare Tunnel: prod-veridata (running on VeriServer 155.117.45.162)
                    └── http://datazo-ops:8080 (Docker network) OR http://172.17.0.1:8084
                          └── datazo-ops (FastAPI, :8080)
                                └── db (postgres:16-alpine, internal + 127.0.0.1:5432)
                                └── db-backup (daily pg_dump -Fc -> ./backups)
```

### Tunnel Routing Choice
- **Option A (preferred if `cloudflared` runs in Docker on the same host):** attach `datazo-ops` to the existing tunnel Docker network and route `ops.datazo.io` → `http://datazo-ops:8080`, keeping `APP_BIND_HOST=127.0.0.1` and `APP_PORT=8084` untouched (matches `odoo-learning`, `hermes`, `openclaw`, `n8n`).
- **Option B (fallback):** bind `APP_BIND_HOST=172.17.0.1` (or `0.0.0.0` firewalled) and route `ops.datazo.io` → `http://172.17.0.1:8084` (matches `crm.veridatapro.com`).

> Final choice will be confirmed once we inspect `docker ps` and `cloudflared`'s network on `VeriServer`.

---

## 3. Security & Environment Configuration

1. **Secrets on VPS (`/opt/datazo-ops/.env` or `~/datazo/ops/.env`):**
   - Generate a strong `POSTGRES_PASSWORD`.
   - Set `BASIC_AUTH_USER` and `BASIC_AUTH_PASSWORD` (protects all UI and `/api/*` routes while keeping `/healthz` public for monitoring).
   - Carry over existing API keys (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `REOON_API_KEY`, `REOON_MODE`, `BOUNCEBAN_API_KEY`) without committing `.env` to git.
   - Set `DRY_RUN=true` initially for smoke testing, then flip to `false` when ready for live runs.
   - Optional: copy `ops/credentials/google-sa.json` if Google Sheets export is needed.
2. **Optional Cloudflare Access:** Can be layered on top of Basic Auth later if SSO/email OTP is desired.
3. **Firewall / Exposure:** Never expose Postgres (`5432`) publicly; keep bound to `127.0.0.1:5432`.

---

## 4. Deployment Steps

1. **Branch creation (local):**
   - Create and switch to `feat/deploy-ops-vps` from `main` in `/Users/uguazelli/Documents/Projects/Datazo`.
2. **Pre-flight inspection on VPS (`ssh VeriServer`):**
   - Check disk space, Docker & Compose versions, existing ports (`5432`, `8084`), and which Docker network `cloudflared` uses.
   - Note: if another Postgres container already binds host port `5432`, remove/remap the host port binding for `db` in Compose (only internal container-to-container `db:5432` is required by `datazo-ops` and `db-backup`).
3. **Sync project to VPS:**
   - Create target directory on VPS (e.g., `/opt/datazo-ops` or `~/apps/datazo-ops`).
   - Sync `ops/` (excluding `.env`, `backups/`, `.venv/`, `__pycache__/`, `data/*.db` unless migrating).
   - Provision VPS `.env` with strong Postgres + Basic Auth credentials and existing API keys.
4. **Start & verify stack on VPS:**
   - `docker compose up --build -d`
   - Verify `docker compose ps` shows `db`, `datazo-ops`, and `db-backup` healthy.
   - Verify `curl -fsS http://127.0.0.1:8084/healthz` returns `{"status":"ok","database":"ok"}`.
   - Optionally migrate legacy SQLite `ops/data/datazo_ops.db` via `scripts/migrate_sqlite_to_pg.py`.
5. **Configure Cloudflare (via Cloudflare API):**
   - Update `prod-veridata` tunnel ingress (append rule **before** the catch-all `http_status:404` rule):
     - `hostname`: `ops.datazo.io`
     - `service`: `http://datazo-ops:8080` (Option A) or `http://172.17.0.1:8084` (Option B)
   - Create proxied DNS `CNAME` record in zone `datazo.io` (`6dc9ec39d4876186fb7049fe4ad30c5c`):
     - `name`: `ops`
     - `content`: `fdc390fe-0006-4579-bb96-2a34f4187e6d.cfargotunnel.com`
     - `proxied`: `true`
     - `ttl`: `1` (Auto)
6. **End-to-end verification:**
   - `curl -i https://ops.datazo.io/healthz` → HTTP `200`, `{"status":"ok","database":"ok"}`.
   - `curl -i https://ops.datazo.io/` → HTTP `401` (Basic Auth challenge) when Basic Auth is enabled.
   - Authenticated request / browser check → UI loads cleanly over HTTPS.
   - Confirm all existing `*.veridatapro.com` tunnel routes remain unaffected.

---

## 5. Rollback Plan

- **Cloudflare:** Remove the `ops.datazo.io` DNS CNAME and revert `prod-veridata` ingress to version `87` (removing only the `ops.datazo.io` entry).
- **VPS:** `docker compose down` in the deploy directory (retains `pgdata` volume and `./backups`).

---

## 6. Confirmed Decisions

1. **Auth:** HTTP Basic Auth (`BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` in `/opt/datazo-ops/.env`).
2. **Mode:** `DRY_RUN=false` (live APIs enabled).
3. **Legacy SQLite data:** Fresh Postgres database — no migration from `ops/data/datazo_ops.db`.
4. **VPS deploy path:** `/opt/datazo-ops`.
