from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db import utc_now_iso

_HIGH_PRIORITY_TECHS = (
    "HubSpot",
    "Salesforce",
    "Marketo",
    "Klaviyo",
    "RD Station",
    "ActiveCampaign",
    "Intercom",
    "Drift",
    "Zendesk",
    "Shopify",
    "WooCommerce",
    "Stripe",
    "Meta Pixel",
    "Google Ads",
    "LinkedIn Insight",
    "Segment",
    "Mixpanel",
    "PostHog",
    "Amplitude",
    "Chili Piper",
)


def _pick_top_techs(tech_stack: list[str], limit: int = 2) -> list[str]:
    ranked = [t for t in _HIGH_PRIORITY_TECHS if t in tech_stack]
    if len(ranked) < limit:
        for t in tech_stack:
            if t not in ranked and t not in ("Google Workspace", "Microsoft 365", "Cloudflare"):
                ranked.append(t)
            if len(ranked) >= limit:
                break
    return ranked[:limit]


def build_signal_for_lead(lead: sqlite3.Row | dict[str, Any], company: sqlite3.Row | dict[str, Any] | None) -> tuple[str, str, str]:
    """Returns (buying_signal, signal_source, signal_category)."""
    extra_raw = lead["extra_json"] if lead["extra_json"] else "{}"
    try:
        extra = json.loads(extra_raw) if isinstance(extra_raw, str) else dict(extra_raw)
    except (json.JSONDecodeError, TypeError):
        extra = {}

    if company is not None:
        has_open_jobs = bool(company["has_open_jobs"])
        jobs_snippet = (company["jobs_snippet"] or "").strip()
        careers_url = (company["careers_url"] or "").strip()
        try:
            tech_stack = json.loads(company["tech_stack_json"] or "[]")
        except (json.JSONDecodeError, TypeError):
            tech_stack = []
        business_summary = (company["business_summary"] or "").strip()
    else:
        has_open_jobs = False
        jobs_snippet = ""
        careers_url = ""
        tech_stack = []
        business_summary = ""

    # Priority 1: Open jobs / ATS detected
    if has_open_jobs and jobs_snippet:
        source = f"ATS detectado ({careers_url})" if careers_url else "Scan da homepage"
        return jobs_snippet, source, "hiring"

    # Priority 2: Recent job change from Apollo
    job_change = str(extra.get("job_change") or "").strip()
    if job_change and job_change.lower() not in ("no", "false", "0", "none"):
        label = job_change if len(job_change) <= 60 else job_change[:57] + "..."
        return f"Mudança recente: {label}", "Export Apollo", "job-change"

    # Priority 3: High-signal Tech Stack / Ads pixels detected
    top_techs = _pick_top_techs(tech_stack, limit=2)
    if top_techs:
        signal_text = f"Usa {' + '.join(top_techs)}"
        return signal_text, "Scan HTML/DNS do site", "tech-ads"

    # Priority 4: Objective business summary from Step 3
    if business_summary:
        short = business_summary if len(business_summary) <= 85 else business_summary[:82] + "..."
        return short, "Resumo IA da homepage", "context"

    # Priority 5: Careers link (non-ATS) or Apollo industry fallback
    if careers_url:
        return "Página de carreiras ativa", f"Site ({careers_url})", "hiring"

    ind = (lead["industry"] or "").strip()
    if ind:
        return f"Atuação em {ind}", "Dados Apollo", "context"
    return "Empresa B2B verificada", "Verificação de domínio", "context"


def enrich_signals_for_batch(conn: sqlite3.Connection, batch_id: int) -> int:
    rows = conn.execute(
        """
        SELECT l.*
        FROM leads l
        WHERE l.batch_id = ?
          AND l.dedup_status = 'active'
          AND l.email_status IN ('verified', 'catch_all_safe')
          AND l.signal_manual = 0
        """,
        (batch_id,),
    ).fetchall()

    companies = {
        int(r["id"]): r
        for r in conn.execute(
            "SELECT * FROM batch_companies WHERE batch_id = ?", (batch_id,)
        ).fetchall()
    }

    now = utc_now_iso()
    updated = 0
    for lead in rows:
        comp = companies.get(int(lead["company_id"])) if lead["company_id"] else None
        signal, source, category = build_signal_for_lead(lead, comp)
        conn.execute(
            """
            UPDATE leads
            SET buying_signal = ?, signal_source = ?, signal_category = ?, updated_at = ?
            WHERE id = ?
            """,
            (signal, source, category, now, int(lead["id"])),
        )
        updated += 1
    return updated
