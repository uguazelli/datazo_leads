# Spec 003 — Field Guidance, Required/Optional Indicators & Material Design 3 Contrast Overhaul

**Status:** Implemented  
**Branch:** `feat/003-field-guidance-ux-polish`  
**Scope:** Frontend visual contrast system, forms, dialogs, tooltips, and layout polish (`ops/web/index.html`, `ops/web/styles.css`, `ops/web/app.js`). Pure vanilla CSS (no external UI framework or build step). Zero backend or API contract changes required.  
**Design References:** Material Design 3 (tonal elevation & state layers), `frontend-design`, `impeccable` (Operate + Clarify + Bolder modes), and Modern Web Guidance (`tooltip`, `required-field-feedback`).

---

## 1. Problems Observed (Screenshots & Code Audit)

1. **Flat, low-contrast visual hierarchy ("all mixed like one thing"):** `--canvas` (`#F5F7FA`), `--surface` (`#FFFFFF`), and `--surface-muted` (`#F8FAFC`) sit within 2–3% luminance of each other with faint `9%` opacity hairlines and near-invisible shadows. The sidebar, step rail, active panel, nested `<details>` blocks, and form inputs blend into one pale sheet. `Plus Jakarta Sans` is also only loaded up to weight `600`, leaving headings, KPIs, and field labels (`12px` muted grey) visually timid.
2. **No field-level necessity indicators or explanations:** Across `Clients & retainer memory`, `New batch`, `Batch settings`, `Signal editor`, and Steps 3–6, operators cannot tell at a glance which fields are required, recommended, or optional, or what happens if a field is left blank.
3. **Unclear `Settings & APIs` integrations:** Optional third-party integrations (`SearchApi`, `Meta Ad Library`, `BounceBan`, `Firecrawl`, `Google Sheets`) only display `Not set` without saying whether they are required, optional, free, or paid, or what free fallback already runs without them.
4. **Clipped `Save client` button in `Clients & retainer memory`:** The modal scrolls the entire two-column body while `"Default batch settings for this client"` starts expanded (`open`), pushing the primary `Save client` action off the bottom edge of the viewport.
5. **Truncated `<select>` option text (`Company repeat rule`):** `"Block delivered companies (Recommen..."` collides with the native dropdown arrow inside `.form-grid-2`.
6. **Truncated Step 5 rail tab (`Signals & e...`):** `"Signals & export"` paired with the `"Free"` badge overflows the 6-column journey rail at standard desktop widths, while the other 5 steps use crisp single words.
7. **Competing primary CTAs & loud empty export bar on Step 5:** When `0 ready to deliver`, both `Build final list` and `Save 3-file pack` render as `.btn-primary` simultaneously, and all export links look active even though there are 0 leads to export.
8. **Accessibility & WCAG 1.4.13 gaps in current `.tip-btn` and forms:**
   - Moving the pointer off `.tip-btn` hides `.tip-pop` immediately, failing WCAG 1.4.13 (Hoverable — pointer cannot move onto the tooltip text).
   - `popovertargetaction="toggle"` closes a tooltip if a user hovers first and then clicks.
   - Missing `role="tooltip"` on `.tip-pop` and live `aria-expanded` synchronization on toggletip triggers.
   - Missing post-interaction `:user-invalid` / `aria-invalid` validation feedback on required fields.

---

## 2. Visual System — Material Design 3–Inspired Contrast & Tonal Elevation

Replace the flat pale palette with a crisp, **high-contrast, 5-layer Material Design 3 (M3)–inspired surface hierarchy** using pure vanilla CSS custom properties in `ops/web/styles.css`. Keep `Plus Jakarta Sans` (adding bold weight `700`) for UI prose and `JetBrains Mono` strictly for emails, domains, counts, and JSON. Keep sentence case everywhere — no all-caps eyebrows, no middle-dot meta strings, no trailing arrows on buttons.

### 2.1 Five Distinct Surface & Contrast Layers

| Layer | Role | Tokens / Values | Visual Effect |
| :--- | :--- | :--- | :--- |
| **1. Dark Navigation Rail** | Global sidebar (batches, client filter, mode toggle, settings) | Background `#0F172A`, card/hover `#1E293B`, divider `#334155`, primary ink `#F8FAFC`, secondary ink `#94A3B8` | Unmistakably anchors the left rail and separates navigation from the working canvas. |
| **2. Tinted M3 Canvas** | Main workspace background (`--canvas`) | `#E8EDF5` (cool slate tint, replacing near-white `#F5F7FA`) | Gives elevated white cards strong figure-ground lift immediately. |
| **3. Elevated Primary Cards** | Active step panel, journey rail, dialogs (`--surface`) | `#FFFFFF`, `1px solid #CBD5E1` (`--outline-variant`), M3 shadows (`--elev-1`, `--elev-2`, `--elev-3`) | Every primary workspace region reads as a crisp, separate card with real depth. |
| **4. Recessed Tonal Containers** | Nested `<details>`, `.stat-strip` tiles, `.option-card`, journey cost strip, table `<thead>`, Clients modal left list (`--surface-container`) | `#F1F5F9` with `1px solid #CBD5E1` border | Clearly separates sub-sections from their parent white card without stacking extra shadows. |
| **5. M3 Outlined Inputs** | `input`, `select`, `textarea` | Resting: `#F8FAFC` fill + `1.5px solid #94A3B8` (`--outline`). Focus: `#FFFFFF` fill + `2px solid #1D4ED8` + `0 0 0 3px rgba(29, 78, 216, 0.16)` ring | Form fields are immediately recognizable and never blend into white surfaces. |

### 2.2 Elevation & Outline Tokens (`:root`)

```css
:root {
  --canvas: #E8EDF5;
  --surface: #FFFFFF;
  --surface-container: #F1F5F9;
  --surface-container-high: #E2E8F0;
  --surface-hover: #E2E8F0;

  --outline-variant: #CBD5E1;
  --outline: #94A3B8;

  /* Dark navigation rail */
  --rail-bg: #0F172A;
  --rail-surface: #1E293B;
  --rail-line: #334155;
  --rail-ink: #F8FAFC;
  --rail-ink-muted: #94A3B8;

  /* High-contrast text roles */
  --ink: #0F172A;
  --ink-secondary: #1E293B;
  --ink-muted: #475569;

  /* M3 Elevation */
  --elev-1: 0 1px 3px rgba(15, 23, 42, 0.08), 0 1px 2px rgba(15, 23, 42, 0.06);
  --elev-2: 0 6px 16px -4px rgba(15, 23, 42, 0.10), 0 2px 6px -2px rgba(15, 23, 42, 0.06);
  --elev-3: 0 24px 48px -12px rgba(15, 23, 42, 0.28), 0 4px 12px -2px rgba(15, 23, 42, 0.12);
  --elev-btn: 0 2px 6px rgba(29, 78, 216, 0.28);
}
```

### 2.3 Bold Typography & Contrast

- Load `Plus Jakarta Sans` weights **`400;500;600;700`** in `ops/web/index.html` (adding weight `700`).
- Use bold `#0F172A` (`700`) for `h1` (`24px`), `h2` (`18px`), and KPI stat numbers (`22px–28px`, tabular numerals).
- Upgrade `.field-label` from timid `12px` muted grey to **`13px`, weight `600`, `#1E293B`**.

### 2.4 M3 Button, Journey Rail & Dialog Hierarchy

- **Buttons:**
  - `.btn-primary` (Filled): solid `#1D4ED8`, `#FFFFFF` `600` text, `--elev-btn` shadow, hover lift, tactile press (`transform: scale(0.985)`).
  - `.btn-secondary` (Filled Tonal): `#DBEAFE` (or `#E2E8F0` neutral tonal) fill with `#1E3A8A` (or `#0F172A`) `600` text — clearly distinct from both primary and outlined buttons.
  - `.btn-quiet` (Outlined): `#FFFFFF` fill, `1.5px solid #CBD5E1` border, `#1E293B` text.
- **Journey Rail:**
  - Active step: `#DBEAFE` tonal fill, `2px solid #1D4ED8` border, solid `#1D4ED8` step circle, `700` weight `#0F172A` step title, `--elev-1` lift.
  - Completed step: solid `#15803D` check circle with crisp `#DCFCE7` wash and `#86EFAC` border.
- **Dialogs (`<dialog>`):**
  - `#F8FAFC` tinted `.dialog-head` and sticky `.dialog-foot` / `.client-form-actions` separated by crisp `1px solid #CBD5E1` dividers.
  - `--elev-3` shadow over a stronger backdrop scrim (`rgba(15, 23, 42, 0.52)`).

### 2.5 Consistent 3-Tier Necessity Vocabulary (Never Color-Only)

| Tier | Label | CSS Class | High-Contrast Visual Treatment | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| **Required** | `Required` | `.req-badge.req-required` | `#B91C1C` text on `#FEE2E2` fill, `1px solid #FCA5A5` border | Pairs with native `required` attribute; invalid state shows ONLY after user interaction (`:user-invalid`), never on initial load. |
| **Recommended** | `Recommended` | `.req-badge.req-recommended` | `#1D4ED8` text on `#DBEAFE` fill, `1px solid #93C5FD` border | Does not block submit, but clearly signals fields that strongly improve results (e.g., `Client`, `Target ICP`). |
| **Optional** | `Optional` | `.req-badge.req-optional` | `#475569` text on `#F1F5F9` fill, `1px solid #CBD5E1` border | Tells operators immediately which fields can be safely left blank or at their defaults. |

### 2.6 One Primary Action Per State

Never show two `.btn-primary` buttons competing inside the same step panel. When a step's prerequisite isn't met yet (e.g., Step 5 with `0 ready to deliver`), keep the build button primary and mute/disable downstream export actions.

---

## 3. Reusable Field Header & Accessible Toggletip Component

### Recommended Implementation: Declarative Startup Hydrator

Rather than duplicating ~45 identical SVG `?` buttons and popover trees across `ops/web/index.html`, place lightweight declarative attributes on each `.field` container and run a single `hydrateFieldGuidance()` pass in `ops/web/app.js` on startup:

```html
<!-- Authored markup in index.html -->
<div class="field" data-field-req="required" data-field-help="Name used to identify this client across weekly batches and memory checks. Required to save.">
  <label for="clName">Client name</label>
  <input id="clName" type="text" required data-error="err-clName" placeholder="e.g., Acme Retainer" />
  <div id="err-clName" class="field-error">Client name is required.</div>
</div>
```

`hydrateFieldGuidance()` transforms each `.field[data-field-req]` / `.field[data-field-help]` into a uniform semantic header row (skipping any node already hydrated):

```html
<!-- Hydrated DOM -->
<div class="field">
  <div class="field-head">
    <label class="field-label" for="clName">Client name</label>
    <span class="field-meta">
      <span class="req-badge req-required">Required</span>
      <button
        type="button"
        class="tip-btn"
        data-tip-for="tip-clName"
        popovertarget="tip-clName"
        popovertargetaction="show"
        aria-label="About Client name"
        aria-expanded="false"
      ><!-- existing 14x14 ? SVG icon --></button>
      <div id="tip-clName" popover="hint" role="tooltip" class="tip-pop">
        Name used to identify this client across weekly batches and memory checks. Required to save.
      </div>
    </span>
  </div>
  <input id="clName" type="text" required data-error="err-clName" placeholder="e.g., Acme Retainer" />
  <div id="err-clName" class="field-error">Client name is required.</div>
</div>
```

### Modern Web Guidance Compliance — `tooltip`

1. **Top-layer `popover="hint"` + Safari fallback:** Keep the existing `beforetoggle` capture fallback that switches `hint` → `auto` when the browser doesn't natively support `popover="hint"`.
2. **Use `popovertargetaction="show"` (never `toggle`):** Hovering usually opens the toggletip first; clicking immediately after must keep it open rather than toggling it closed. `Escape`, light dismiss, or losing interest closes it.
3. **Explicit ARIA semantics:**
   - Every `.tip-pop` carries `role="tooltip"` and sits immediately after its trigger button in DOM order.
   - Every `.tip-btn` carries a descriptive `aria-label="About <Field label>"` and `aria-expanded="false|true"`.
   - Sync `aria-expanded` in a single **capturing** `document.addEventListener('toggle', ..., true)` listener (`toggle` does not bubble).
   - Never move focus into the popover when shown (WCAG 3.2.1).
4. **WCAG 1.4.13 (Dismissible, Hoverable, Persistent):**
   - Open on `pointerenter` and keyboard `focus` / click (`Enter`/`Space`).
   - On `pointerleave` from `.tip-btn` **or** `.tip-pop`, start a short `120ms` close timer; cancel the timer if the pointer enters the paired `.tip-pop` or `.tip-btn`. This lets users safely move their pointer onto tooltip text (e.g., magnifier users) without the tooltip vanishing.
   - Dismiss on `Escape`, outside click, or losing focus/pointer from both trigger and tooltip.
5. **Viewport-aware positioning:** Keep `position: fixed` viewport clamping in `positionTip()` (flip above/below, clamp left/right inside `10px` viewport margins) so tooltips never clip inside `<dialog>` modals or scrollable tables. *(Optional progressive enhancement: `@supports (position-area: block-start)` gated positioning when available, leaving `positionTip()` for browsers without anchor positioning.)*

### Modern Web Guidance Compliance — `required-field-feedback`

1. **No preemptive red borders:** Never style untouched empty required fields as invalid on dialog open. Use `:is(:user-invalid, .user-invalid-fallback)` so visual errors appear only after user interaction (blur after edit, or submit attempt).
2. **Non-color error indicator:** Display a visible `.field-error` line below the input (e.g., `Client name is required.`) paired with a border shift so error state is never conveyed by color alone.
3. **Dynamic ARIA bridge (`syncAria`):**
   - Initialize every `input`, `select`, `textarea` with `aria-invalid="false"`.
   - On `blur`, `input`, `change`, `invalid` (capture phase), and `reset`, sync `aria-invalid="true"` to match `:user-invalid`.
   - Append/remove the field's `data-error` ID in `aria-describedby` **only while invalid** (so screen readers never read hidden error text from page load).
   - Announce blur errors via a single `.visually-hidden` `aria-live="polite"` page region with a short delay (`500ms`) so it doesn't collide with the next focused field's announcement.
4. **Keep submit buttons enabled:** Do not disable `Save client` / `Create batch` / `Save settings` for missing fields; clicking submit triggers `:user-invalid` and moves focus to the first missing required field.

---

## 4. Complete Field-by-Field Catalog

Every field tooltip must explain **what the field does** and **what happens if left blank / at its default**.

### 4.1 Clients & Retainer Memory (`#clientsDialog`)

| Field | Element ID | Indicator | Tooltip Copy |
| :--- | :--- | :--- | :--- |
| Client name | `#clName` | `Required` | Unique name for this client. Used to group batches and keep repeat-prevention memory separate from other clients. Required to save. |
| Signal language | `#clSignalLang` | `Optional` | Language used for AI summaries, homepage hooks, and buying signals for this client's new batches. Defaults to English (EN). |
| Company repeat rule | `#clDedupMode` | `Required` | Controls whether previously delivered companies can appear in future batches for this client. Defaults to blocking delivered companies. |
| Company cooldown (days) | `#clCooldown` | `Optional` | Days to wait before a delivered company can be targeted again. Leave at 0 to block forever (or apply the cap permanently). |
| Priority hiring / signal keywords | `#clSignalKeywords` | `Optional` | Comma-separated role or department terms (e.g., Account Executive, RevOps) used to rank open jobs higher in Step 5. Leave blank to use role-based matching only. |
| Default ICP | `#clIcp` | `Recommended` | Target company profile pre-filled whenever you start a batch for this client. Leave blank to type it per batch. |
| Negative criteria | `#clNegIcp` | `Optional` | Comma-separated words or industries to auto-reject during AI qualification (e.g., bakery, nonprofit). Leave blank to rely on your ICP alone. |
| Default max per company | `#clMaxDomain` | `Optional` | Default limit of contacts delivered from the same company per batch. Defaults to 2. |
| Default target titles | `#clTitles` | `Optional` | Comma-separated job titles prioritized when picking the best contacts at each company. Leave blank to keep Apollo's default ranking. |
| Default Google Sheet URL | `#clSheetUrl` | `Optional` | Pre-fills the destination Google Sheet for this client's batches. Only needed if you export to Google Sheets (requires a service account in Settings). |
| Enable BounceBan by default | `#clBounceBan` | `Optional` | Pre-checks the BounceBan option for catch-all emails on new batches. Off by default to avoid extra verification costs. |
| Import prior leads or domains | `#clSuppressInput` | `Optional` | Paste emails, domains, or CSV lines delivered before using Datazo Ops so they are skipped in Step 1. Leave blank if starting fresh. |

### 4.2 Create a New Batch (`#newBatchDialog`)

| Field | Element ID | Indicator | Tooltip Copy |
| :--- | :--- | :--- | :--- |
| Client (retainer memory) | `#nbClientSelect` | `Recommended` | Links this batch to a client's memory so previously delivered people and companies are skipped in Step 1. Leave as Standalone for one-off lists. |
| Batch name | `#nbName` | `Required` | Short label to identify this run in the sidebar (e.g., Acme Corp Week 2). Required to create the batch. |
| Target leads | `#nbTarget` | `Required` | Maximum number of verified contacts to allocate to Delivered in Step 5. Defaults to 500; extras go into Reserve backup. |
| Max per company | `#nbMaxDomain` | `Required` | Hard cap on how many contacts can come from the same company in this batch. Defaults to 2 to spread outreach across accounts. |
| Signal language | `#nbSignalLang` | `Optional` | Language for AI business summaries, website hooks, and buying signals in this batch. Inherits from the selected client or defaults to English (EN). |
| Ideal customer profile (ICP) | `#nbIcp` | `Recommended` | Plain-English description of companies that should pass Step 3 AI qualification. Leaving it blank uses a generic B2B filter. |
| Negative criteria | `#nbNegIcp` | `Optional` | Comma-separated segments or keywords to reject during Step 3 (e.g., bakery, school, nonprofit). Leave blank to reject only via your ICP prompt. |
| Priority job titles | `#nbTitles` | `Optional` | Comma-separated roles ranked highest when choosing which contacts to verify and deliver per company. Leave as default for typical B2B decision-makers. |
| Google Sheet URL or ID | `#nbSheetUrl` | `Optional` | Destination spreadsheet for the optional Step 5 Google Sheets export. Leave blank if exporting CSV packs locally. |
| Also check catch-all emails with BounceBan | `#nbBounceBan` | `Optional` | Sends catch-all emails that Reoon cannot confirm to BounceBan for a second check (~$0.008/email). Off by default to keep costs low. |

### 4.3 Batch Settings (`#editRulesDialog`)

Uses the same 10 fields and tooltips as **Create a New Batch** (`#cfgName`, `#cfgClientSelect`, `#cfgTarget`, `#cfgMaxDomain`, `#cfgSignalLang`, `#cfgIcp`, `#cfgNegIcp`, `#cfgTitles`, `#cfgSheetUrl`, `#cfgBounceBan`), plus:

| Field | Element ID | Indicator | Tooltip Copy |
| :--- | :--- | :--- | :--- |
| Backup buffer | `#cfgBuffer` | `Optional` | Extra contacts per company verified beyond Max per company so Reserve has clean backups if top emails bounce. Defaults to 2; set to 0 to minimize Reoon credits. |

### 4.4 Inline Workspace Controls (Steps 3, 4, 5 & 6)

| Step | Field | Element ID | Indicator | Tooltip Copy |
| :--- | :--- | :--- | :--- | :--- |
| Step 3 | Who should be approved? | `#inlineIcpPrompt` | `Recommended` | Plain-English description sent to OpenRouter AI when qualifying each live homepage. Edit before running Qualify remaining to refine accuracy. |
| Step 3 | Who should be rejected? | `#inlineNegIcp` | `Optional` | Comma-separated exclusions the AI must reject (e.g., bakery, hospital, local retail). Leave blank if your approval criteria are enough. |
| Step 4 | Also check catch-all emails with BounceBan | `#inlineBounceBan` | `Optional` | Already has `#tip-catchall` — keep and upgrade to WCAG 1.4.13 hoverable toggletip with `Optional` badge. |
| Step 5 | Google Sheet URL or ID | `#expSheetUrl` | `Optional` | Spreadsheet URL or ID where Step 5 writes Approved Leads, Summary & QA, and Replacement Log tabs. Leave blank if using CSV packs. |
| Step 5 | Webhook URL | `#expWebhookUrl` | `Optional` | HTTPS endpoint (CRM, Zapier, Make, n8n) that receives delivered leads as JSON. Leave blank if not pushing via webhook. |
| Step 5 | Field mapping JSON | `#expWebhookMapping` | `Optional` | Maps your destination JSON keys to Datazo column names. Leave as default unless your receiving endpoint expects different field names. |
| Step 6 | Hard-bounced email addresses | `#bounceInput` | `Required` | Paste one bounced email per line (or upload a CSV above). Required to preview or confirm Reserve replacements. |
| Step 6 | Also update the connected Google Sheet | `#replaceSyncSheets` | `Optional` | Automatically appends confirmed swaps to the Replacement Log tab if a Google Sheet is configured and connected. |

### 4.5 Signal Picker / Editor (`#signalPickerDialog`)

| Field | Element ID | Indicator | Tooltip Copy |
| :--- | :--- | :--- | :--- |
| Custom buying signal | `#sigCustomText` | `Required` | Short factual outreach hook saved for this lead and marked as a manual override so rebuilds won't overwrite it. Required to save a custom signal. |
| Evidence URL | `#sigCustomUrl` | `Optional` | Optional link proving the hook (job post, news article, or ad library link). Leave blank if no URL is needed. |

### 4.6 Settings & APIs (`#settingsDialog`)

Each integration row shows a **Necessity badge**, a **Cost badge** (`Free`, `Freemium`, or `Paid`), and a **`?` toggletip** explaining what works without it:

| Integration | Necessity | Cost | Tooltip Copy |
| :--- | :--- | :--- | :--- |
| Database (PostgreSQL) | `Required` | `Free` | Stores clients, batches, leads, delivery memory, and shared 30-day/7-day caches. Required for the app to run. |
| Basic Auth (VPS protection) | `Recommended` | `Free` | Password-protects the web UI and API when hosted online. Health checks remain public. Set `BASIC_AUTH_USER` and `BASIC_AUTH_PASSWORD` in `.env`. |
| OpenRouter (AI qualification) | `Required` | `Paid` | Needed in Live mode for Step 3 ICP qualification and homepage hooks (~$0.0004/company with DeepSeek Flash fast mode). Test mode simulates it for free. |
| Firecrawl (fail-only fallback) | `Optional` | `Freemium` | Only runs when free website checks hit Cloudflare/WAF blocks or empty JS-only pages (~1,000 free credits/mo on Cloud, or self-host). Without it, Step 2 uses free HTTP only. |
| Reoon Email Verifier | `Required` | `Paid` | Primary bulk email verifier used in Step 4 Live mode (~$0.001/email). Test mode simulates it for free. |
| BounceBan (catch-all check) | `Optional` | `Paid` | Second-pass check only for catch-all addresses Reoon cannot confirm (~$0.008/email). Leave blank to skip catch-alls and save money. |
| SearchApi (Google Ads Transparency) | `Optional` | `Paid` | Looks up exact active Google Ads counts and links in Step 5. Paid monthly subscription (from $40/mo after 100 free trial calls). Without it, free ad-pixel detection still runs. |
| Meta Ad Library (FB/IG ads) | `Optional` | `Free` | Free Meta Graph token, **but** Meta's API only returns commercial ads delivered in the EU/UK (not US/BR-only commercial ads). Leave blank unless you target EU/UK advertisers. |
| Google Sheets export | `Optional` | `Free` | Lets Step 5 and Step 6 push tabs directly to Google Sheets via a Service Account JSON file. Local 3-file CSV export works with zero setup. |

---

## 5. Layout & UX Fixes (Directly From Screenshots)

### 5.1 `Clients & retainer memory` Modal & Sticky Footer
- Make `.clients-editor` scroll cleanly while pinning `.client-form-actions` (with `Save client` and `Delete client`) as a sticky footer (`position: sticky; bottom: 0; background: var(--surface); border-top: 1px solid var(--line); padding: 12px 0; z-index: 2;`) so `Save client` is **never** clipped off the bottom of the dialog.
- Apply the same sticky footer pattern to `.dialog-foot` inside `#newBatchDialog` and `#editRulesDialog` (`dialog-body` scrolls; `dialog-foot` remains visible).
- Collapse `"Default batch settings for this client"` by default (remove `open` attribute on `<details>` in `#clientsDialog`). In `selectClient()`, show a brief status note inside its `<summary>` (e.g., `Default batch settings for this client (configured)` vs `(optional)`) when defaults exist.
- Fix `Company repeat rule` `<select>` truncation:
  - Shorten option labels:
    - `Block delivered companies (default)`
    - `Cumulative cap across weeks`
    - `Block delivered people only`
  - Add right padding (`padding-right: 32px`) to `select` elements in `styles.css` so text never collides with the native dropdown chevron.

### 5.2 6-Step Journey Rail (`Signals & e...` Truncation Fix)
- Rename Step 5 rail tab label in `ops/web/index.html` from `Signals & export` to **`Export`** so all 6 tabs are crisp single words (`Import`, `Websites`, `Qualify`, `Emails`, `Export`, `Bounces`) with zero ellipsis truncation.
- Keep the Step 5 panel `<h2>` descriptive: `Review buying signals and export`.
- Update the Step 4 continuation button text from `Continue to Signals & export` to `Continue to Export` for vocabulary cohesion (`impeccable/clarify`).
- Set `white-space: nowrap` on `.step-name` and verify no clipping at `1440px`, `1280px`, `1120px`, and `820px`.

### 5.3 Step 5 CTA Hierarchy & Empty State
- When `stats.delivered === 0`:
  - `Build final list` (`#runAllocateBtn`) stays `.btn-primary`.
  - `Save 3-file pack` (`#savePackBtn`) switches to `.btn-secondary` and `disabled = true`.
  - `Copy QA summary` (`#copyQaTextBtn`) is `disabled = true`.
  - CSV download links (`#dlDeliveredBtn`, `#dlQaBtn`, `#dlRejectedBtn`, `#dlReserveBtn`) get `aria-disabled="true"` and `.is-disabled` styling (`pointer-events: none; opacity: 0.5`).
  - Show a concise inline helper note in the export hero: `"Build your final list first to unlock exports."`
- When `stats.delivered > 0`:
  - `Save 3-file pack` becomes `.btn-primary`.
  - All export buttons/links unlock (`disabled = false`, remove `aria-disabled` / `.is-disabled`).
  - `Build final list` shifts to `.btn-secondary` with label `Rebuild final list`.

---

## 6. File-by-File Implementation Guide

### `ops/web/index.html`
- Add font weight `700` to the `Plus Jakarta Sans` Google Fonts `<link>` (`wght@400;500;600;700`).
- Convert `<label class="field">` containers to `<div class="field" data-field-req="..." data-field-help="...">` with explicit `<label for="...">` pointing to each input/select/textarea.
- Add `.field-error` `<div id="err-...">` directly under each required input (`#clName`, `#nbName`, `#nbTarget`, `#nbMaxDomain`, `#cfgName`, `#cfgTarget`, `#cfgMaxDomain`, `#bounceInput`, `#sigCustomText`) and link via `data-error="err-..."`.
- Shorten `#clDedupMode` option labels and remove `open` from the default-settings `<details>` inside `#clientsDialog`.
- Rename Step 5 rail tab to `Export` and Step 4 next button to `Continue to Export`.
- Keep all existing element IDs, `name` attributes, and backend form contracts unchanged.

### `ops/web/styles.css`
- Update `:root` tokens to the 5-layer Material Design 3–inspired system (`--canvas: #E8EDF5`, `--surface: #FFFFFF`, `--surface-container: #F1F5F9`, `--outline-variant: #CBD5E1`, `--outline: #94A3B8`, dark rail tokens `--rail-bg: #0F172A` / `--rail-surface: #1E293B`, and `--elev-1/2/3/btn` shadows).
- Restyle `.sidebar` as the high-contrast dark navigation rail (`#0F172A` background, `#1E293B` cards/active items, `#F8FAFC`/`#94A3B8` text).
- Upgrade primary cards (`.journey-card`, `.panel-surface`) with `--elev-1`/`--elev-2` elevation and `#CBD5E1` borders; set recessed sub-containers (`.stat-strip`, nested `<details>`, `.option-card`, cost bar, table `<thead>`, `.clients-sidebar`) to `#F1F5F9`.
- Style `input`, `select`, `textarea` with `#F8FAFC` resting fill and `1.5px solid #94A3B8` outline, lifting to `#FFFFFF` + `2px solid #1D4ED8` + focus ring on `:focus-visible`.
- Style M3 button hierarchy (Filled `.btn-primary` with `--elev-btn` + press scale, Filled Tonal `.btn-secondary`, Outlined `.btn-quiet`) and active/completed journey rail nodes.
- Style `<dialog>` modals with `--elev-3` shadow, stronger scrim (`rgba(15, 23, 42, 0.52)`), and `#F8FAFC` tinted headers + sticky bottom footers.
- Add `.field-head`, `.field-label` (`13px`, `600`, `#1E293B`), `.field-meta`, high-contrast `.req-badge` (`req-required`, `req-recommended`, `req-optional`).
- Add `:is(:user-invalid, .user-invalid-fallback)` and `.field-error` styles (visible only after interaction).
- Add `.visually-hidden` utility for the single polite live-region error announcer.
- Add `padding-right: 32px` on `select` elements and `white-space: nowrap` on `.step-name`.
- Add `.integ-badges` styling for Necessity + Cost badges in `Settings & APIs`, and `.is-disabled` styling for locked export links.

### `ops/web/app.js`
- Add `hydrateFieldGuidance()` called during startup init to generate uniform `.field-head` + `.req-badge` + SVG `?` `.tip-btn` + `popover="hint" role="tooltip"` markup from `data-field-req` / `data-field-help`.
- Upgrade `setupModernOverlays()` for WCAG 1.4.13 hoverable tooltips:
  - Keep Safari `beforetoggle` fallback (`hint` → `auto`).
  - Add 120ms close grace timer across `.tip-btn` ↔ `.tip-pop` `pointerenter`/`pointerleave` so users can hover onto the tooltip without it vanishing.
  - Add capturing `toggle` listener on `document` syncing `aria-expanded` on every matching `.tip-btn`.
- Add `setupFieldValidation()` implementing Modern Web Guidance's `syncAria` bridge for `:user-invalid` (`aria-invalid`, conditional `aria-describedby` linking `data-error`, single polite live region announcer, and `UserInvalidFallback` if `:user-invalid` is unsupported).
- Update `renderSettingsDialog()` to render Necessity badge + Cost badge + working `?` toggletip for all 9 integrations.
- Update `renderStats()` in Step 5 to toggle single primary CTA and lock/unlock export buttons when `stats.delivered === 0` vs `> 0`.
- Update `selectClient()` to reflect whether client defaults are populated in the collapsed `<details>` summary.

---

## 7. Acceptance Criteria & Verification Plan

### Acceptance Criteria
1. Clear 5-layer Material Design 3–inspired visual separation across the entire app: dark `#0F172A` navigation rail vs `#E8EDF5` tinted canvas vs elevated `#FFFFFF` primary cards vs `#F1F5F9` recessed sub-containers vs `#94A3B8`-outlined inputs, with bold `700`-weight headings/KPIs and WCAG AA contrast (`>= 4.5:1` for text, `>= 3:1` for UI controls/borders).
2. Every field in `Clients & retainer memory`, `New batch`, `Batch settings`, Steps 3–6 inline forms, and `Signal picker` shows a visible high-contrast `Required`, `Recommended`, or `Optional` badge **and** a working `?` toggletip explaining its purpose and blank/default behavior.
3. All 9 rows in `Settings & APIs` display Necessity (`Required` / `Recommended` / `Optional`), Cost (`Free` / `Freemium` / `Paid`), and a `?` toggletip (explicitly noting SearchApi is a paid subscription and Meta Ad Library only covers EU/UK commercial ads).
4. Tooltips satisfy WCAG 1.4.13: dismissible via `Escape`, hoverable (pointer can move onto tooltip text without closing), persistent while hovered/focused, opened by click via `popovertargetaction="show"`, synced with `aria-expanded`, and never clipped inside `<dialog>` modals or tables.
5. Required fields show **no** red error state on initial open; errors appear only after interaction (blur/submit) with visible non-color text and synced `aria-invalid` / `aria-describedby`.
6. `Clients & retainer memory` keeps `Save client` fully visible via a sticky `#F8FAFC` footer, collapses default settings initially, and displays `Company repeat rule` without clipping.
7. The 6-step rail displays `Import`, `Websites`, `Qualify`, `Emails`, `Export`, `Bounces` with zero truncation at `1280px` and `1440px`, with a bold high-contrast active step state.
8. Step 5 shows exactly one primary button (`Build final list` when `0` leads, `Save 3-file pack` when `> 0`) and disables empty exports when `0 ready to deliver`.

### Verification Commands & Checks
```bash
node --check ops/web/app.js
cd ops && docker compose run --rm datazo-ops pytest -v
```
Plus visual verification at `1280×800` and `1440×900` checking:
- `Clients & retainer memory` modal (sticky `Save client`, unclipped select, tooltips inside modal)
- `New batch` and `Batch settings` modals (required/optional badges, post-blur `:user-invalid` feedback)
- `Settings & APIs` dialog (necessity + cost badges + tooltips)
- Step 5 workspace (`Export` tab unclipped, empty state disables exports with single primary CTA)
