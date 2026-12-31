# Spec 001 — Guided UI/UX Redesign for Datazo Ops

**Status:** In progress  
**Branch:** `feat/001-ui-ux-redesign`  
**Audience:** Non-technical and technical operators preparing ~500-lead B2B client batches

## 1. Problem

The first UI exposed every pipeline detail at once:
- Five dense summary cards mixed developer numbering (`Steps 1+4+5a`, `Steps 5b+8`) with action buttons.
- Four separate tabs (`Companies & ICP`, `Leads`, `Export`, `Bounce Replacement`) did not match the 5 cards above them, leaving first-time operators unsure what to click next.
- Essential controls (ICP description, BounceBan catch-all toggle, target lead goal) were hidden inside a collapsed `ICP Rules` panel.
- Logs, API error messages, simulated dry-run reasons, and buying signals still leaked Portuguese strings into the English UI.
- CSS-only tooltips risked clipping inside scrollable tables and lacked click/touch support.

## 2. Goal

Redesign Datazo Ops into a calm, self-explanatory, **6-step guided workbench** in plain English so anyone can run a client batch from raw Apollo CSV to exported CSV (and handle post-send bounce replacements) without guessing what to click next or needing to read technical docs.

## 3. Guided 6-Step Journey

Clicking any step in the numbered horizontal rail opens one focused workspace panel for that step only (`role="tablist"` / `role="tabpanel"`). Each step shows a completion checkmark when done, a short plain-English explanation of what happens (and whether it uses API credits), and one clear primary button.

1. **Import** — Drag-and-drop CSV upload zone (or click to browse) plus a one-click sample loader (60 leads). Shows clean post-import summary counts (rows read, unique leads kept, duplicates removed, companies found) and a compact summary of the batch goal and ideal customer profile. Primary continuation: open step 2.
2. **Websites** — Checks every unique company website once for free (DNS and HTTP), drops dead or parked domains, and scans for installed tools and open job boards. Shows a clean filterable domain table (`All`, `Live`, `Dead / parked`).
3. **Qualify** — Two gentle phases: first test 25 companies to make sure the ideal customer description works well, review each company with clear Approve / Reject buttons, then qualify all remaining companies. Includes an inline `<details>` editor for the ICP description and negative criteria right where the operator makes decisions.
4. **Emails** — Shows the estimated Reoon verification count before running. Places the **BounceBan for catch-all** toggle inline with a plain-English cost/benefit explanation (no hidden panel hunting). Displays a clean status bar breakdown (Valid, Catch-all safe, Catch-all skipped, Invalid / risky).
5. **Export** — Builds the final list (generates buying signals, enforces max contacts per company, and splits Delivered vs Reserve backup pool). Lets operators search and edit buying signals inline, switch between Delivered and Reserve, and immediately **Save CSV to folder** (`ops/output/`) or **Download CSV**. Optional **Google Sheets** and **Webhook JSON** exports live inside collapsed `<details>` panels.
6. **Bounces** — Paste hard-bounced emails or load a bounce CSV, preview exact 1-for-1 replacements from the Reserve pool (respecting max contacts per company), confirm the swap, and save a replacements CSV to `ops/output/`.

## 4. Visual & Writing Direction

Informed by the installed `frontend-design` skill and Modern Web Guidance:

- **Palette:**
  - Canvas: `#F4F6F8` (cool light paper)
  - Surface: `#FFFFFF` (flat, hairline-bordered `#DDE3EA` panels — no heavy grey shadow kit)
  - Ink: `#142033` (deep slate navy), Secondary `#475569`, Muted `#64748B`
  - Primary accent: `#1D4ED8` (hover `#1E40AF`, soft wash `#EFF6FF`)
  - Verified / complete: `#15803D` (wash `#ECFDF3`)
  - Caution / test mode: `#B45309` (wash `#FFFBEB`)
  - Error / dead / bounced: `#B91C1C` (wash `#FEF2F2`)
- **Typography:** `Plus Jakarta Sans` for headings, navigation, and UI prose; `JetBrains Mono` strictly for email addresses, domains, counts that align tabularly, and JSON mapping. Sentence case everywhere — no all-caps eyebrows, no middle-dot meta strings, no trailing arrows on buttons.
- **Layout:** Compact 248px left sidebar (brand, clear `Test mode` / `Live mode` toggle, `New batch`, batch list with step progress, `Settings & APIs`) paired with a calm, generous single-column workspace capped at `1120px` and left-aligned for comfortable scanning.
- **Memorable focal element:** The connected 6-step horizontal journey rail with crisp numbered nodes, live per-step counts, and emerald checkmarks when each phase finishes. Everything else stays quiet.
- **Accessible interactions:**
  - Native `<dialog>` modals for `New batch`, `Batch settings`, and `Settings & APIs` with `overscroll-behavior: contain` and click-outside light-dismiss fallback.
  - Top-layer `[popover="hint"]` toggletips (`?` buttons) with Safari `beforetoggle` fallback (`hint` → `auto`) and viewport-aware positioning so help text works on hover, click, and keyboard focus without ever clipping inside scroll containers.
  - Native `<details>` elements for raw execution logs, advanced creation options, inline ICP editing, Google Sheets, and Webhook JSON.

## 5. Backend English Consistency

Translate remaining Portuguese user-facing strings in `ops/app/` (domain fail reasons, ATS job hints, OpenRouter system prompt and dry-run reasons, email verify logs, buying signals, allocation logs, export messages, and API validation errors) without renaming SQLite columns or API status enum values.

## 6. Acceptance Criteria

1. Opening `http://localhost:8080` shows a clean English UI with zero Portuguese leaking in labels, logs, signals, or simulated AI output.
2. Operators see one focused step panel at a time across the 6-step journey (`Import`, `Websites`, `Qualify`, `Emails`, `Export`, `Bounces`).
3. New batches can be created with just name, target leads, and ICP description (advanced settings collapsed).
4. Step 3 shows inline ICP editing and clear Sample 25 → Qualify remaining flow; Step 4 shows the BounceBan toggle inline with Reoon credit estimate; Step 5 puts `Save CSV to folder` and `Download CSV` front and center with Google Sheets and Webhook collapsed.
5. Modals use native `<dialog>` and `?` help buttons use top-layer `[popover]` toggletips that never clip inside tables.
6. All existing tests plus a test for `POST /api/batches/{id}/export/save-csv` pass inside Docker.
