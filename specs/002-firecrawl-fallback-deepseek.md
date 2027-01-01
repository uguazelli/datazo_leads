# Spec 002 — Firecrawl Fail-Only Fallback, Extraction Fixes & DeepSeek Flash (No Reasoning)

**Status:** Implemented  
**Branch:** `feat/002-firecrawl-fallback-deepseek`  
**Scope:** Step 2 website extraction & fallback (`domains.py`, `firecrawl.py`), Step 3 ICP classification (`icp_ai.py`), additive Postgres tracking (`db.py`), and minimal UI visibility (`index.html`, `app.js`).

## 1. Problem

Auditing Step 2 (`ops/app/pipeline/domains.py`) and Step 3 (`ops/app/pipeline/icp_ai.py`) surfaced four issues that degrade ICP accuracy and waste coverage, especially when using fast non-reasoning models like DeepSeek Flash:

1. **900-character nav-bar truncation bug:** `domains.py` stores up to 3,500 chars in `domains_cache.homepage_text`, but writes only `homepage_text[:900]` into `batch_companies.homepage_excerpt`. `icp_ai.py` only queries `domains_cache.homepage_text` when `homepage_excerpt` is empty — so Step 3 almost always sends only the first 900 chars of raw page text (often cookie banners and mega-menus) to the LLM.
2. **False-positive `parked` drops on JS-rendered SPAs:** `domains.py` marks any `200 OK` page with `< 35` chars of visible text as `is_parked = True` (`domain_status = 'parked'`), silently excluding live React, Vite, Angular, Wix, and Framer companies whose initial HTML is an empty JS shell (`<div id="root"></div>`).
3. **WAF-protected sites enter Step 3 blind:** Cloudflare, Akamai, and Incapsula `403`/`429`/`503` domains are stored with `homepage_text = ""`, producing zero `website_hook`, incomplete tech/ATS detection, and weak ICP decisions guessed from company name, domain, and Apollo industry alone.
4. **Unconstrained reasoning on OpenRouter hybrid models:** `icp_ai.py` does not pass OpenRouter's `reasoning: {"enabled": false}` parameter, so hybrid DeepSeek models can spend extra latency and tokens on hidden thinking traces.

## 2. Goal & Architecture

Keep website checking fast and mostly free, rescue only failed/JS-shell domains with Firecrawl (1 credit/page for clean Markdown + raw HTML), and qualify **100% of live websites** consistently with **DeepSeek Flash (no reasoning)** via OpenRouter.

### Two-Tier Step 2 (Websites)

- **Tier 1 (Free — handles ~75–85% of B2B websites):** DNS `A`/`AAAA` + `MX` lookup followed by `httpx` GET (20× concurrency) with local boilerplate stripping (`<nav>`, `<footer>`, `<header>`, `<aside>`, and cookie-banner elements, falling back to full body text if stripped content is too short) keeping up to **4,000 chars** of clean copy.
- **Tier 2 (Fail-Only Firecrawl Fallback):** Runs **only** when Tier 1 hits a WAF block (`403`/`429`/`503`) or a JS-SPA/thin page (`< 180` chars of visible text and not matching `_PARKED_SIGNATURES`).
  - Never calls Firecrawl on dead DNS (`no A/AAAA`) or healthy static HTML.
  - Requests `formats: ["markdown", "rawHtml"]` and `onlyMainContent: true` (**1 credit/page** — never the 5-credit JSON/Extract format).
  - Runs `_detect_tech_and_careers()` on Firecrawl's `rawHtml` so CRM, pixel, and ATS detection remain intact.
  - Caches rescued results in PostgreSQL `domains_cache` for **30 days** so repeated domains across batches cost 0 credits.
- **Cloud and self-hosted compatible:** Works with **Firecrawl Cloud** (`https://api.firecrawl.dev/v2` + `FIRECRAWL_API_KEY`, where the Free tier's 1,000 credits/month covers ~5,000–6,500 domains/month in fallback mode with built-in anti-bot bypass) **and** **self-hosted Firecrawl** (`http://<host>:3002/v1` with optional key when `USE_DB_AUTHENTICATION=false`). No heavy Firecrawl containers are added to `ops/docker-compose.yml`.

### Step 3 (Qualify — DeepSeek Flash, No Reasoning)

- Classifies **100% of live websites** (both free `httpx`-scraped and Firecrawl-rescued) under the same ICP prompt and model for consistent scoring and `website_hook` output.
- Always reads full `domains_cache.homepage_text` (up to 4,000 chars) first, falling back to `batch_companies.homepage_excerpt`.
- Sends `"reasoning": {"enabled": false}` when `OPENROUTER_DISABLE_REASONING=true` (with automatic HTTP `400` retry fallback if a model rejects the field), plus light retry/backoff on transient `429`/`5xx` errors.

### Unit Economics (per 1,000 Unique Domains)

| Component | Strategy A: 100% Firecrawl | Strategy B: Fail-Only Fallback *(Target)* | Strategy C: Free-Only Fixes |
| :--- | ---: | ---: | ---: |
| DeepSeek Flash (no reasoning, ~1.2k in / 150 out) | ~$0.35 | ~$0.35 | ~$0.35 |
| Firecrawl Cloud Hobby ($19 / 5k cr = $0.0038/cr) | $3.80 | **$0.76** (~20% fails) | $0.00 |
| Firecrawl Cloud Standard ($99 / 100k cr = $0.0010/cr) | $1.00 | **$0.20** (~20% fails) | $0.00 |
| **Total / 1,000 companies** | $1.35 – $4.15 | **$0.55 – $1.11** | **$0.35** |
| WAF / Cloudflare & JS-SPA recovery | High | **High** (pays only on fails) | None |

> Note: Firecrawl Cloud's Free tier (1,000 credits/month) covers ~5,000–6,500 domains/month at $0 in fail-only mode.

### Pipeline Flow

```mermaid
flowchart LR
    A[Domain] --> B{30d Postgres Cache?}
    B -- Hit --> Z[Apply Cached Result - $0]
    B -- Miss --> C[Free DNS + MX Lookup]
    C -- No A/AAAA --> D[Dead - $0]
    C -- Live DNS --> E[Free httpx GET - 20x conc.]
    E --> F{Clean HTML >= 180 chars<br/>& not WAF?}
    F -- Yes ~75-85% --> G[Local Main-Content Clean<br/>+ Tech/ATS Scan - $0]
    F -- No: WAF 403/429/503<br/>or JS SPA / thin HTML --> H{Firecrawl Fallback<br/>Enabled?}
    H -- Yes --> I[Firecrawl /scrape<br/>markdown + rawHtml - 1 cr]
    I --> J[Tech/ATS Scan on rawHtml<br/>+ Clean Markdown -> Cache 30d]
    H -- No --> K[Keep WAF/Thin Fallback - $0]
    G --> L[Step 3: DeepSeek Flash<br/>reasoning.enabled=false]
    J --> L
    K --> L
```

## 3. Configuration & Environment (`ops/app/config.py`, `ops/.env.example`)

- `OPENROUTER_MODEL` — document `deepseek/deepseek-v4.1-flash` option in `.env.example`.
- `OPENROUTER_DISABLE_REASONING=true` — disables reasoning/thinking tokens on hybrid OpenRouter models.
- `FIRECRAWL_API_KEY=` — required for Firecrawl Cloud; optional for self-hosted instances with `USE_DB_AUTHENTICATION=false`.
- `FIRECRAWL_BASE_URL=https://api.firecrawl.dev/v2` — Cloud default; override to `http://<host>:3002/v1` (or `/v2`) for self-hosted.
- `FIRECRAWL_MODE=fallback` — allowed values: `off` | `fallback` | `always`. Active when `mode != "off"` and either `FIRECRAWL_API_KEY` is set or `FIRECRAWL_BASE_URL` points to a non-default self-hosted endpoint.
- `FIRECRAWL_CONCURRENCY=4` — safe default under Firecrawl Hobby's 5-concurrent cap (tune to `2` on Free or up to `25` on Standard).
- `FIRECRAWL_TIMEOUT_SECONDS=25.0` — per-request scrape timeout.
- Expose `firecrawl` (configured, mode, base_url) and `openrouter.disable_reasoning` in `get_integrations_status()`.

## 4. Database Changes (`ops/app/db.py`)

Additive changes only (no column renames or enum value changes per `AGENTS.md`):

- Add `scrape_source TEXT NOT NULL DEFAULT 'http'` to both `domains_cache` and `batch_companies` in `SCHEMA_STATEMENTS` and idempotent `MIGRATION_STATEMENTS` (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`).
  - Values: `'http'`, `'firecrawl'`, `'simulated'`.
- Include `scrape_source` in `serialize_company()`.
- Add `domains_firecrawl_rescued` count in `get_batch_stats()` so operators can track Firecrawl's exact rescue rate per batch.

## 5. Backend Module Plan

### `[NEW] ops/app/pipeline/firecrawl.py`
- Lightweight async `httpx` client (zero new pip dependencies):
  - `is_firecrawl_enabled() -> bool`
  - `scrape_url_firecrawl(client: httpx.AsyncClient, url: str) -> dict[str, Any]`
- Posts to `{FIRECRAWL_BASE_URL}/scrape` with `{"url": url, "formats": ["markdown", "rawHtml"], "onlyMainContent": True, "timeout": int(timeout_s * 1000)}`.
- Sends `Authorization: Bearer <key>` only when `FIRECRAWL_API_KEY` is non-empty (supports keyless self-hosted instances).
- Handles HTTP `402` (credits exhausted) gracefully by signaling the batch runner to disable Firecrawl for remaining domains without crashing the job, and handles `429` (rate limit) without failing the domain check.

### `[MODIFY] ops/app/pipeline/domains.py`
- Update `_extract_page_text(html)` to strip `<script>`, `<style>`, `<noscript>`, `<svg>`, `<iframe>`, plus `<nav>`, `<footer>`, `<header>`, `<aside>`, and common cookie-banner nodes (falling back to full body text if stripped text is too short), retaining up to `4000` chars.
- Add `_looks_like_js_shell(html, page_text)` to detect empty JS shells (`<div id="root">`, `<div id="app">`, `__next`, `enable javascript`, script-heavy thin pages) so live SPAs are not falsely marked `parked`.
- Run Firecrawl fallback behind a dedicated `asyncio.Semaphore(settings.firecrawl_concurrency)` only for WAF-blocked (`403`/`429`/`503`) or JS-SPA/thin (`< 180` chars, non-parked) domains.
- When Firecrawl succeeds, run `_detect_tech_and_careers()` on `rawHtml`, re-check parked signatures on Markdown, store up to `4000` chars in `homepage_text`, set `scrape_source = "firecrawl"`, and clear `is_waf_protected` when real content is recovered.
- Log a concise summary at completion (e.g., `Firecrawl rescued 14/82 domains (14 credits used; cached 30d).`).

### `[MODIFY] ops/app/pipeline/icp_ai.py`
- Always prefer `domains_cache.homepage_text[:4000]` over `batch_companies.homepage_excerpt` (fixes the 900-char truncation bug).
- Include `"reasoning": {"enabled": False}` in the OpenRouter payload when `settings.openrouter_disable_reasoning` is `True`.
- Retry once without `reasoning` if OpenRouter returns HTTP `400` mentioning `reasoning` (matching the existing `response_format` fallback pattern).
- Add light retry/backoff on transient `429` / `5xx` responses.

## 6. Minimal UI Transparency (`ops/web/index.html`, `ops/web/app.js`)

- Add **Firecrawl** status row in **Settings & APIs** showing configured state and active mode (`fallback`, `always`, or `off`).
- Show OpenRouter fast-mode status in **Settings & APIs** (e.g., `OpenRouter (deepseek/deepseek-v4.1-flash, fast mode)`).
- Display a subtle `JS rendered` badge on Step 2 domain rows where `scrape_source === "firecrawl"`.
- Keep Step 2 cost label clear (`Free` when Firecrawl is off; optional fail-only fallback note when enabled) and align `COST_PER_ICP` with DeepSeek Flash (`0.0004`).

## 7. Acceptance Criteria & Verification Plan

### Acceptance Criteria
1. Healthy static sites return full main content (up to 4,000 chars, nav/footer stripped) via free `httpx` and never call Firecrawl.
2. Dead DNS domains never call Firecrawl.
3. Live JS-SPA shells (`<div id="root"></div>`) are no longer falsely dropped as `parked`.
4. WAF-blocked (`403`/`429`/`503`) and JS-SPA/thin domains trigger Firecrawl in `fallback` mode, populate Markdown + tech/ATS data from `rawHtml`, record `scrape_source = 'firecrawl'`, and cache for 30 days.
5. Both Cloud (`FIRECRAWL_API_KEY` set) and keyless self-hosted (`FIRECRAWL_BASE_URL` overridden) Firecrawl configurations work; HTTP `402` short-circuits remaining Firecrawl calls cleanly without failing Step 2.
6. Step 3 passes up to 4,000 chars from `domains_cache.homepage_text` and sends `"reasoning": {"enabled": false}` to OpenRouter (with HTTP `400` fallback retry).
7. Settings & APIs displays Firecrawl and OpenRouter fast-mode status; Step 2 table marks Firecrawl-rescued domains with `JS rendered`.

### Automated Tests (`ops/tests/test_firecrawl_and_icp.py`)
- Boilerplate stripping (`<nav>`, `<footer>`, `<header>`, `<aside>`) and short-text fallback in `_extract_page_text`.
- JS-SPA detection prevents false `parked` status.
- Fail-only Firecrawl trigger matrix (skips dead DNS and healthy HTML; runs on WAF and JS-SPA/thin).
- Keyless self-hosted vs keyed Cloud header behavior and graceful `402` credit-exhaustion handling.
- `icp_ai.py` reads full `domains_cache.homepage_text` (> 900 chars) and sends `reasoning: {"enabled": False}` with HTTP `400` retry fallback.

### Verification Commands
```bash
cd ops && docker compose run --rm datazo-ops pytest -v
node --check ops/web/app.js
```
