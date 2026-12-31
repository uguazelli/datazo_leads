from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

import httpx

from app.config import settings
from app.db import db_session, get_effective_dry_run, utc_now
from app.job_runner import JobContext


def _build_system_prompt(signal_language: str) -> str:
    lang_label = "Brazilian Portuguese (pt-BR)" if signal_language == "pt-br" else "English"
    return (
        "You are a strict B2B lead qualification analyst.\n"
        "Read the company's homepage information and decide whether it matches the client's Ideal Customer Profile (ICP).\n"
        "Reply ONLY with a valid JSON object containing exactly these keys:\n"
        "{\n"
        '  "is_icp": true or false,\n'
        '  "confidence": integer from 0 to 100,\n'
        '  "reason": "1 short, objective sentence in English explaining the decision",\n'
        f'  "business_summary": "1 factual sentence in {lang_label} describing what the company sells or does",\n'
        f'  "website_hook": "1 concrete, factual outreach hook spotted on the homepage in {lang_label} '
        '(e.g., product launch, funding announcement, new market expansion, self-serve free trial, enterprise case study, named client proof), '
        'or empty string if nothing specific is present"\n'
        "}\n"
        "No markdown, no text outside the JSON."
    )


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, flags=re.S)
    if match:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"AI response is not valid JSON: {text[:180]}")


def _simulate_icp(
    comp: dict[str, Any],
    icp_prompt: str,
    negative_icp: str,
    signal_language: str = "en",
) -> dict[str, Any]:
    blob = " ".join([
        comp.get("clean_company_name", ""),
        comp.get("domain", ""),
        comp.get("industry", ""),
        comp.get("homepage_excerpt", ""),
    ]).lower()

    neg_terms = [
        t.strip().lower()
        for t in re.split(r"[,;\n]+", negative_icp or "")
        if len(t.strip()) >= 3
    ]
    builtin_off_icp = ("bakery", "padaria", "florist", "nonprofit", "school", "clinic", "hospital")

    for term in neg_terms:
        if term in blob:
            return {
                "is_icp": False,
                "confidence": 88,
                "reason": f"Excluded: matches negative criterion ('{term}').",
                "business_summary": f"Operates in {comp.get('industry') or 'an excluded segment'}.",
                "website_hook": "",
            }
    if any(k in blob for k in builtin_off_icp):
        return {
            "is_icp": False,
            "confidence": 85,
            "reason": "Off-ICP: consumer or institutional segment outside target profile (simulated).",
            "business_summary": f"{comp.get('clean_company_name') or comp['domain']} operates in {comp.get('industry') or 'local retail'}.",
            "website_hook": "",
        }

    pos_tokens = [
        tok for tok in re.findall(r"[a-zA-ZÀ-ÿ]{4,}", icp_prompt or "")
        if tok.lower() not in {"para", "com", "empresas", "that", "with", "from", "this", "sobre", "foco"}
    ]
    matches = sum(1 for tok in set(pos_tokens) if tok.lower() in blob)
    h = int(hashlib.md5(comp["domain"].encode("utf-8")).hexdigest()[:6], 16)

    name = comp.get("clean_company_name") or comp["domain"]
    ind = comp.get("industry") or "B2B"

    hooks_en = [
        f"Offers a self-serve free trial and ROI calculator for {ind} teams",
        f"Highlights enterprise customer case studies on the homepage",
        f"Recently launched an automated workflow suite for mid-market {ind}",
        "",
        "",
    ]
    hooks_pt = [
        f"Oferece teste gratuito self-serve e calculadora de ROI para times de {ind}",
        f"Destaca cases de clientes enterprise na página inicial",
        f"Lançou recentemente uma suíte de automação para empresas de {ind}",
        "",
        "",
    ]
    hook_pool = hooks_pt if signal_language == "pt-br" else hooks_en

    if matches > 0 or (h % 5 != 0):
        score = min(96, 72 + matches * 6 + (h % 13))
        summary = (
            f"{name} entrega soluções de {ind} para empresas."
            if signal_language == "pt-br"
            else f"{name} provides {ind} solutions for businesses."
        )
        return {
            "is_icp": True,
            "confidence": score,
            "reason": f"Matches ICP: offering and size fit the {ind} target profile (simulated).",
            "business_summary": summary,
            "website_hook": hook_pool[h % len(hook_pool)],
        }
    return {
        "is_icp": False,
        "confidence": 64,
        "reason": "Weak ICP fit: homepage lacks clear signals for the target profile (simulated).",
        "business_summary": f"{name} operates in a general niche.",
        "website_hook": "",
    }


async def _classify_via_openrouter(
    client: httpx.AsyncClient,
    comp: dict[str, Any],
    icp_prompt: str,
    negative_icp: str,
    signal_language: str = "en",
) -> dict[str, Any]:
    api_key = settings.openrouter_api_key.strip()
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not configured in ops/.env. Enable Test Mode or add your key."
        )

    excerpt = ""
    with db_session() as conn:
        row = conn.execute(
            "SELECT homepage_text FROM domains_cache WHERE domain = %s", (comp["domain"],)
        ).fetchone()
        if row and row["homepage_text"]:
            excerpt = str(row["homepage_text"]).strip()[:4000]
    if not excerpt:
        excerpt = (comp.get("homepage_excerpt") or "").strip()[:4000]

    user_prompt = (
        f"Target ICP:\n{icp_prompt or 'Active B2B companies with a live website'}\n\n"
        f"Negative Criteria (reject if matched):\n{negative_icp or 'None specified'}\n\n"
        f"Company: {comp.get('clean_company_name') or comp['domain']}\n"
        f"Domain: {comp['domain']}\n"
        f"Industry (Apollo): {comp.get('industry') or 'Unknown'}\n"
        f"Employees (Apollo): {comp.get('employees') or 'Unknown'}\n"
        f"Website title: {comp.get('page_title') or 'N/A'}\n"
        f"Homepage text:\n{excerpt or '(Website text unavailable — evaluate using name, domain, title, and industry)'}"
    )

    url = f"{settings.openrouter_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": settings.openrouter_model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _build_system_prompt(signal_language)},
            {"role": "user", "content": user_prompt},
        ],
    }
    if settings.openrouter_disable_reasoning:
        payload["reasoning"] = {"enabled": False}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://datazo.io",
        "X-Title": "Datazo Ops",
    }

    resp: httpx.Response | None = None
    transient_attempts = 0
    for _ in range(5):
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            transient_attempts += 1
            if transient_attempts > 2:
                raise
            await asyncio.sleep(0.8 * transient_attempts)
            continue

        if resp.status_code == 400:
            err_low = (resp.text or "").lower()
            dropped_param = False
            if "response_format" in payload and "response_format" in err_low:
                payload.pop("response_format", None)
                dropped_param = True
            if "reasoning" in payload and "reasoning" in err_low:
                payload.pop("reasoning", None)
                dropped_param = True
            if dropped_param:
                continue

        if resp.status_code in (429, 500, 502, 503, 504):
            transient_attempts += 1
            if transient_attempts > 2:
                break
            await asyncio.sleep(0.8 * transient_attempts)
            continue

        break

    if resp is None:
        raise RuntimeError("OpenRouter request failed without a response.")
    if resp.status_code >= 400:
        raise RuntimeError(f"OpenRouter HTTP {resp.status_code}: {resp.text[:240]}")

    body = resp.json()
    content = body["choices"][0]["message"]["content"]
    parsed = _parse_json_object(content)

    is_icp = bool(parsed.get("is_icp", False))
    try:
        confidence = max(0, min(100, int(parsed.get("confidence", 50))))
    except (TypeError, ValueError):
        confidence = 50
    reason = str(parsed.get("reason", "")).strip()[:300]
    summary = str(parsed.get("business_summary", "")).strip()[:300]
    hook = str(parsed.get("website_hook", "")).strip()[:220]
    return {
        "is_icp": is_icp,
        "confidence": confidence,
        "reason": reason,
        "business_summary": summary,
        "website_hook": hook,
    }


async def run_icp_classification(ctx: JobContext, mode: str = "sample", sample_size: int = 25) -> None:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        batch = conn.execute("SELECT * FROM batches WHERE id = %s", (ctx.batch_id,)).fetchone()
        if batch is None:
            raise RuntimeError("Batch not found.")
        icp_prompt = batch["icp_prompt"] or ""
        negative_icp = batch["negative_icp"] or ""
        signal_language = batch.get("signal_language") or "en"

        if mode == "sample":
            companies = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM batch_companies
                    WHERE batch_id = %s AND domain_status = 'alive' AND icp_status = 'pending'
                    ORDER BY id ASC
                    LIMIT %s
                    """,
                    (ctx.batch_id, sample_size),
                ).fetchall()
            ]
        else:
            companies = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM batch_companies
                    WHERE batch_id = %s AND domain_status = 'alive' AND icp_status = 'pending'
                    ORDER BY id ASC
                    """,
                    (ctx.batch_id,),
                ).fetchall()
            ]

    if not companies:
        await ctx.set_total(0, "No pending companies left to qualify.")
        return

    if not dry_run and not settings.openrouter_api_key.strip():
        raise RuntimeError(
            "OPENROUTER_API_KEY is not configured in ops/.env. Add your key or switch to Test Mode."
        )

    mode_label = f"sample ({len(companies)})" if mode == "sample" else f"remaining ({len(companies)})"
    fast_suffix = ", fast mode" if settings.openrouter_disable_reasoning else ""
    engine = (
        "test mode (local heuristic)"
        if dry_run
        else f"OpenRouter ({settings.openrouter_model}{fast_suffix})"
    )
    await ctx.set_total(len(companies), f"Qualifying {mode_label} via {engine} [lang={signal_language}]...")

    sem = asyncio.Semaphore(8)
    approved_count = 0
    rejected_count = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:

        async def _worker(comp: dict[str, Any]) -> None:
            nonlocal approved_count, rejected_count
            if ctx.is_cancelled:
                return
            async with sem:
                if ctx.is_cancelled:
                    return
                try:
                    if dry_run:
                        res = _simulate_icp(comp, icp_prompt, negative_icp, signal_language)
                        await asyncio.sleep(0.02)
                    else:
                        res = await _classify_via_openrouter(
                            client, comp, icp_prompt, negative_icp, signal_language
                        )

                    icp_status = "approved" if res["is_icp"] else "rejected"
                    if res["is_icp"]:
                        approved_count += 1
                    else:
                        rejected_count += 1

                    now = utc_now()
                    with db_session() as conn:
                        conn.execute(
                            """
                            UPDATE batch_companies
                            SET icp_status = %s, icp_score = %s, icp_reason = %s,
                                business_summary = %s, website_hook = %s,
                                sample_selected = CASE WHEN %s = TRUE THEN TRUE ELSE sample_selected END,
                                updated_at = %s
                            WHERE id = %s
                            """,
                            (
                                icp_status,
                                int(res["confidence"]),
                                res["reason"],
                                res["business_summary"],
                                res.get("website_hook", ""),
                                mode == "sample",
                                now,
                                int(comp["id"]),
                            ),
                        )
                        if icp_status == "rejected":
                            conn.execute(
                                """
                                UPDATE leads
                                SET delivery_status = 'excluded_icp', updated_at = %s
                                WHERE company_id = %s AND dedup_status = 'active' AND delivery_status = 'candidate'
                                """,
                                (now, int(comp["id"])),
                            )

                    await ctx.advance(
                        succeeded=True,
                        message=f"{comp['domain']} -> {'APPROVED' if res['is_icp'] else 'REJECTED'} ({res['confidence']}%)",
                    )
                except Exception as exc:
                    await ctx.advance(
                        succeeded=False,
                        message=f"{comp['domain']} -> AI error: {exc}",
                    )

        await asyncio.gather(*(_worker(c) for c in companies))

    await ctx.log(f"Qualification complete: {approved_count} approved, {rejected_count} rejected.")
