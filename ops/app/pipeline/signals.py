from __future__ import annotations

import re
from typing import Any

import psycopg

from app.db import ensure_json, utc_now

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
    "TikTok Pixel",
    "Microsoft Ads",
    "Reddit Pixel",
    "Segment",
    "Mixpanel",
    "PostHog",
    "Amplitude",
    "Chili Piper",
)

_PAID_AD_PIXELS = frozenset({
    "Meta Pixel",
    "Google Ads",
    "LinkedIn Insight",
    "TikTok Pixel",
    "Microsoft Ads",
    "Reddit Pixel",
})

# Maps lead title keywords -> relevant open job keywords
_ROLE_AFFINITIES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("sales", "revenue", "cro", "commercial", "comercial", "vendas", "business dev", "bd", "account"),
        ("account executive", "ae", "sdr", "bdr", "sales", "revops", "revenue", "vendas", "comercial", "partnerships"),
    ),
    (
        ("marketing", "cmo", "growth", "demand", "brand", "paid"),
        ("demand gen", "paid media", "growth", "marketing", "seo", "content", "performance", "social"),
    ),
    (
        ("cto", "engineering", "engenharia", "tech", "product", "cpo", "data", "ai", "ia"),
        ("engineer", "developer", "devops", "sre", "product", "data", "ai", "ml", "backend", "full-stack", "engenheiro", "desenvolvedor"),
    ),
    (
        ("coo", "operations", "operações", "operacoes", "customer success", "cs", "support"),
        ("operations", "revops", "customer success", "implementation", "support", "operações", "supply chain"),
    ),
    (
        ("founder", "ceo", "owner", "sócio", "socio", "presidente"),
        ("vp", "head of", "director", "account executive", "sales", "growth", "revops", "diretor"),
    ),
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


def _parse_keywords(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(k).strip().lower() for k in raw if str(k).strip()]
    return [k.strip().lower() for k in re.split(r"[,;\n]+", str(raw)) if k.strip()]


def score_job_relevance(
    job: dict[str, Any],
    lead_title: str,
    client_keywords: list[str],
) -> tuple[int, str]:
    """Returns (score, match_group_label)."""
    j_title = str(job.get("title") or "").lower()
    j_dept = str(job.get("department") or "").lower()
    j_blob = f"{j_title} {j_dept}"
    lead_low = (lead_title or "").lower()

    score = 0
    matched_group = ""

    # 1. Explicit client keywords (+40)
    for kw in client_keywords:
        if kw and kw in j_blob:
            score += 40
            matched_group = matched_group or kw
            break

    # 2. Lead department / title affinity (+25)
    for lead_hints, job_hints in _ROLE_AFFINITIES:
        if any(lh in lead_low for lh in lead_hints):
            if any(jh in j_blob for jh in job_hints):
                score += 25
                if not matched_group:
                    matched_group = j_dept.title() if j_dept else ""
            break

    # 3. Has posting date (+10)
    if job.get("posted_at"):
        score += 10

    return score, matched_group


def _format_funding_signal(extra: dict[str, Any], lang: str) -> str:
    stage = str(extra.get("stage") or "").strip()
    amount = str(extra.get("funding_amount") or "").strip()
    date_str = str(extra.get("funding_date") or "").strip()
    if not stage and not amount:
        return ""
    low_stage = stage.lower()
    if low_stage in ("unknown", "none", "n/a", "privately held", "private", "bootstrapped"):
        if not amount:
            return ""
        stage = ""
    parts = [p for p in (stage, amount) if p]
    core = " ".join(parts) if len(parts) == 1 else f"{parts[0]} ({parts[1]})"
    if date_str:
        core = f"{core}, {date_str[:10]}"
    return f"Captação: {core}" if lang == "pt-br" else f"Funded: {core}"


def build_signal_candidates_for_lead(
    lead: dict[str, Any],
    company: dict[str, Any] | None,
    signal_language: str = "en",
    client_keywords: str | list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Returns ranked concrete buying signals for a lead:
      [{"text", "source", "category", "url", "score"}, ...]
    """
    lang = "pt-br" if str(signal_language or "").lower() == "pt-br" else "en"
    kw_list = _parse_keywords(client_keywords)
    extra = ensure_json(lead.get("extra_json"), {})
    if not isinstance(extra, dict):
        extra = {}

    lead_title = str(lead.get("clean_title") or lead.get("raw_title") or "")
    domain = str(lead.get("domain") or (company.get("domain") if company else "") or "")
    company_url = f"https://{domain}" if domain else ""

    open_jobs: list[dict[str, Any]] = []
    open_jobs_count = 0
    has_open_jobs = False
    jobs_snippet = ""
    careers_url = ""
    tech_stack: list[str] = []
    business_summary = ""
    website_hook = ""
    ads_active_count = 0
    ads_summary = ""
    ads_url = ""
    ads_details: dict[str, Any] = {}

    if company is not None:
        open_jobs = ensure_json(company.get("open_jobs_json"), [])
        if not isinstance(open_jobs, list):
            open_jobs = []
        open_jobs_count = int(company.get("open_jobs_count") or len(open_jobs))
        has_open_jobs = bool(company.get("has_open_jobs"))
        jobs_snippet = str(company.get("jobs_snippet") or "").strip()
        careers_url = str(company.get("careers_url") or "").strip()
        tech_stack = ensure_json(company.get("tech_stack_json"), [])
        if not isinstance(tech_stack, list):
            tech_stack = []
        business_summary = str(company.get("business_summary") or "").strip()
        website_hook = str(company.get("website_hook") or "").strip()
        ads_active_count = int(company.get("ads_active_count") or 0)
        ads_summary = str(company.get("ads_summary") or "").strip()
        ads_url = str(company.get("ads_url") or "").strip()
        ads_details = ensure_json(company.get("ads_details_json"), {})
        if not isinstance(ads_details, dict):
            ads_details = {}

    candidates: list[dict[str, Any]] = []

    # Tier 1: Specific open job roles (score 95)
    if open_jobs:
        scored = [
            (*score_job_relevance(j, lead_title, kw_list), j)
            for j in open_jobs
            if isinstance(j, dict) and j.get("title")
        ]
        if scored:
            scored.sort(key=lambda item: item[0], reverse=True)
            best_score, best_group, best_job = scored[0]
            top_title = str(best_job["title"]).strip()
            top_url = str(best_job.get("url") or careers_url or company_url).strip()
            ats_label = str(best_job.get("ats") or "Careers page").strip()
            total = max(open_jobs_count, len(scored))
            # Count other closely related roles
            related_extra = sum(1 for sc, _, _ in scored[1:] if sc >= 25)

            if lang == "pt-br":
                if related_extra > 0:
                    text = f"Contratando {top_title} + {related_extra} vagas correlatas ({total} abertas)"
                elif total > 1:
                    text = f"Contratando {top_title} ({total} vagas abertas no {ats_label})"
                else:
                    text = f"Vaga aberta: {top_title} ({ats_label})"
                source = f"{ats_label} ao vivo"
            else:
                if related_extra > 0:
                    group_note = f" {best_group}" if best_group else " related"
                    text = f"Hiring {top_title} + {related_extra}{group_note} roles ({total} open)"
                elif total > 1:
                    text = f"Hiring {top_title} ({total} open on {ats_label})"
                else:
                    text = f"Open role: {top_title} ({ats_label})"
                source = f"Live {ats_label} board"

            candidates.append({
                "text": text[:150],
                "source": source,
                "category": "hiring-specific",
                "url": top_url,
                "score": 95 + min(4, best_score // 20),
            })

    # Tier 2: Confirmed active paid ads (score 90)
    if ads_active_count > 0:
        provider = str(ads_details.get("provider") or "Ads").strip()
        fmt = ads_summary or "Active"
        if lang == "pt-br":
            text = f"{ads_active_count} anúncios ativos no {provider} ({fmt})"
            source = f"{provider} Transparency"
        else:
            text = f"Running {ads_active_count} active {provider} ({fmt})"
            source = f"{provider} Transparency"
        candidates.append({
            "text": text[:140],
            "source": source,
            "category": "active-ads",
            "url": ads_url or company_url,
            "score": 90,
        })

    # Tier 3: Recent job change from Apollo (score 85)
    job_change = str(extra.get("job_change") or "").strip()
    if job_change and job_change.lower() not in ("no", "false", "0", "none"):
        label = job_change if len(job_change) <= 65 else job_change[:62] + "..."
        text = f"Mudança recente de cargo: {label}" if lang == "pt-br" else f"Recent role change: {label}"
        candidates.append({
            "text": text,
            "source": "Apollo export",
            "category": "job-change",
            "url": str(lead.get("linkedin_url") or ""),
            "score": 85,
        })

    # Tier 4: Funding / stage from Apollo (score 82)
    funding_text = _format_funding_signal(extra, lang)
    if funding_text:
        candidates.append({
            "text": funding_text[:130],
            "source": "Apollo funding data",
            "category": "funding",
            "url": company_url,
            "score": 82,
        })

    # Tier 5: Concrete AI homepage hook from Step 3 (score 75)
    if website_hook:
        candidates.append({
            "text": website_hook[:150],
            "source": "Homepage insight (AI)" if lang == "en" else "Destaque do site (IA)",
            "category": "website-hook",
            "url": company_url,
            "score": 75,
        })

    # Tier 6: Multiple active paid ad pixels (score 68)
    ad_pixels = [t for t in tech_stack if t in _PAID_AD_PIXELS]
    if len(ad_pixels) >= 2:
        crm_hint = next((t for t in ("HubSpot", "Salesforce", "RD Station", "Klaviyo", "Marketo") if t in tech_stack), "")
        pix_str = " + ".join(ad_pixels[:2])
        if lang == "pt-br":
            text = f"Pixels de mídia ativa: {pix_str}" + (f" (c/ {crm_hint})" if crm_hint else "")
            source = "Scan HTML do site"
        else:
            text = f"Active ad pixels: {pix_str}" + (f" (with {crm_hint})" if crm_hint else "")
            source = "Website HTML scan"
        candidates.append({
            "text": text,
            "source": source,
            "category": "paid-pixels",
            "url": company_url,
            "score": 68,
        })

    # Tier 7: Generic ATS / hiring fallback (score 62)
    if has_open_jobs and jobs_snippet and not open_jobs:
        text = jobs_snippet
        if lang == "pt-br" and text.startswith("Hiring via "):
            text = text.replace("Hiring via ", "Contratando via ", 1)
        candidates.append({
            "text": text,
            "source": "ATS detected" if lang == "en" else "ATS detectado",
            "category": "hiring",
            "url": careers_url or company_url,
            "score": 62,
        })

    # Tier 8: Top CRM/GTM/tech stack (score 55)
    top_techs = _pick_top_techs(tech_stack, limit=2)
    if top_techs:
        text = (
            f"Usa {' + '.join(top_techs)}"
            if lang == "pt-br"
            else f"Uses {' + '.join(top_techs)}"
        )
        candidates.append({
            "text": text,
            "source": "Website HTML/DNS scan" if lang == "en" else "Scan HTML/DNS do site",
            "category": "tech-ads",
            "url": company_url,
            "score": 55,
        })

    # Tier 9: Context fallbacks (score 40..20)
    if business_summary:
        short = business_summary if len(business_summary) <= 105 else business_summary[:102] + "..."
        candidates.append({
            "text": short,
            "source": "AI homepage summary" if lang == "en" else "Resumo da homepage (IA)",
            "category": "context",
            "url": company_url,
            "score": 40,
        })
    elif careers_url and not open_jobs:
        candidates.append({
            "text": "Página de carreiras ativa" if lang == "pt-br" else "Active careers page",
            "source": "Website scan",
            "category": "hiring",
            "url": careers_url,
            "score": 35,
        })

    if not candidates:
        ind = str(lead.get("industry") or "").strip()
        if ind:
            candidates.append({
                "text": f"Setor: {ind}" if lang == "pt-br" else f"Industry: {ind}",
                "source": "Apollo data",
                "category": "context",
                "url": company_url,
                "score": 25,
            })
        else:
            candidates.append({
                "text": "Empresa B2B verificada" if lang == "pt-br" else "Verified B2B company",
                "source": "Domain check",
                "category": "context",
                "url": company_url,
                "score": 20,
            })

    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates


def build_signal_for_lead(
    lead: dict[str, Any],
    company: dict[str, Any] | None,
    signal_language: str = "en",
    client_keywords: str | list[str] | None = None,
) -> tuple[str, str, str, str]:
    """Returns (buying_signal, signal_source, signal_category, signal_url)."""
    candidates = build_signal_candidates_for_lead(
        lead, company, signal_language=signal_language, client_keywords=client_keywords
    )
    top = candidates[0]
    return top["text"], top["source"], top["category"], top["url"]


def enrich_signals_for_batch(conn: psycopg.Connection, batch_id: int) -> int:
    batch = conn.execute(
        "SELECT client_id, signal_language FROM batches WHERE id = %s",
        (batch_id,),
    ).fetchone()
    signal_language = (batch["signal_language"] if batch else "en") or "en"
    client_keywords = ""
    if batch and batch["client_id"] is not None:
        c_row = conn.execute(
            "SELECT signal_keywords, signal_language FROM clients WHERE id = %s",
            (batch["client_id"],),
        ).fetchone()
        if c_row:
            client_keywords = str(c_row["signal_keywords"] or "")
            if not batch["signal_language"]:
                signal_language = str(c_row["signal_language"] or "en")

    rows = conn.execute(
        """
        SELECT l.*
        FROM leads l
        WHERE l.batch_id = %s
          AND l.dedup_status = 'active'
          AND l.email_status IN ('verified', 'catch_all_safe')
          AND l.signal_manual = FALSE
        """,
        (batch_id,),
    ).fetchall()

    companies = {
        int(r["id"]): dict(r)
        for r in conn.execute(
            "SELECT * FROM batch_companies WHERE batch_id = %s", (batch_id,)
        ).fetchall()
    }

    now = utc_now()
    updated = 0
    for lead in rows:
        comp = companies.get(int(lead["company_id"])) if lead["company_id"] else None
        signal, source, category, url = build_signal_for_lead(
            dict(lead), comp, signal_language=signal_language, client_keywords=client_keywords
        )
        conn.execute(
            """
            UPDATE leads
            SET buying_signal = %s, signal_source = %s, signal_category = %s,
                signal_url = %s, updated_at = %s
            WHERE id = %s
            """,
            (signal, source, category, url, now, int(lead["id"])),
        )
        updated += 1
    return updated
