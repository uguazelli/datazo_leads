from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

import httpx

from app.config import settings
from app.db import db_session, get_effective_dry_run, utc_now_iso
from app.job_runner import JobContext

_SYSTEM_PROMPT = """You are a strict B2B lead qualification analyst.
Read the company's homepage information and decide whether it matches the client's Ideal Customer Profile (ICP).
Reply ONLY with a valid JSON object containing exactly these keys:
{
  "is_icp": true or false,
  "confidence": integer from 0 to 100,
  "reason": "1 short, objective sentence in English explaining the decision",
  "business_summary": "1 factual sentence in English describing what the company sells or does (useful as outreach context)"
}
No markdown, no text outside the JSON."""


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
    raise ValueError(f"Resposta da IA não é JSON válido: {text[:180]}")


def _simulate_icp(
    comp: dict[str, Any], icp_prompt: str, negative_icp: str
) -> dict[str, Any]:
    blob = " ".join([
        comp.get("clean_company_name", ""),
        comp.get("domain", ""),
        comp.get("industry", ""),
        comp.get("homepage_excerpt", ""),
    ]).lower()

    # Deterministic negative keywords for realistic off-ICP rejections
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
            }
    if any(k in blob for k in builtin_off_icp):
        return {
            "is_icp": False,
            "confidence": 85,
            "reason": "Off-ICP: consumer or institutional segment outside target profile (simulated).",
            "business_summary": f"{comp.get('clean_company_name') or comp['domain']} operates in {comp.get('industry') or 'local retail'}.",
        }

    # Check positive keyword matches
    pos_tokens = [
        tok for tok in re.findall(r"[a-zA-ZÀ-ÿ]{4,}", icp_prompt or "")
        if tok.lower() not in {"para", "com", "empresas", "that", "with", "from", "this", "sobre", "foco"}
    ]
    matches = sum(1 for tok in set(pos_tokens) if tok.lower() in blob)
    h = int(hashlib.md5(comp["domain"].encode("utf-8")).hexdigest()[:6], 16)

    if matches > 0 or (h % 5 != 0):
        score = min(96, 72 + matches * 6 + (h % 13))
        ind = comp.get("industry") or "B2B"
        return {
            "is_icp": True,
            "confidence": score,
            "reason": f"Matches ICP: offering and size fit the {ind} target profile (simulated).",
            "business_summary": f"{comp.get('clean_company_name') or comp['domain']} provides {ind} solutions for businesses.",
        }
    return {
        "is_icp": False,
        "confidence": 64,
        "reason": "Weak ICP fit: homepage lacks clear signals for the target profile (simulated).",
        "business_summary": f"{comp.get('clean_company_name') or comp['domain']} operates in a general niche.",
    }


async def _classify_via_openrouter(
    client: httpx.AsyncClient,
    comp: dict[str, Any],
    icp_prompt: str,
    negative_icp: str,
) -> dict[str, Any]:
    api_key = settings.openrouter_api_key.strip()
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not configured in ops/.env. Enable Test Mode or add your key."
        )

    excerpt = (comp.get("homepage_excerpt") or "").strip()
    if not excerpt:
        # Check full text in domains_cache if available
        with db_session() as conn:
            row = conn.execute(
                "SELECT homepage_text FROM domains_cache WHERE domain = ?", (comp["domain"],)
            ).fetchone()
            if row and row["homepage_text"]:
                excerpt = row["homepage_text"][:3500]

    user_prompt = (
        f"Target ICP:\n{icp_prompt or 'Active B2B companies with a live website'}\n\n"
        f"Negative Criteria (reject if matched):\n{negative_icp or 'None specified'}\n\n"
        f"Company: {comp.get('clean_company_name') or comp['domain']}\n"
        f"Domain: {comp['domain']}\n"
        f"Industry (Apollo): {comp.get('industry') or 'Unknown'}\n"
        f"Employees (Apollo): {comp.get('employees') or 'Unknown'}\n"
        f"Website title: {comp.get('page_title') or 'N/A'}\n"
        f"Homepage text:\n{excerpt or '(Protected by WAF — evaluate using name, domain, and industry)'}"
    )

    url = f"{settings.openrouter_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.openrouter_model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://datazo.io",
        "X-Title": "Datazo Ops",
    }

    resp = await client.post(url, json=payload, headers=headers)
    if resp.status_code == 400 and "response_format" in resp.text:
        # Some models via OpenRouter reject response_format; retry cleanly without it
        payload.pop("response_format", None)
        resp = await client.post(url, json=payload, headers=headers)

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
    return {
        "is_icp": is_icp,
        "confidence": confidence,
        "reason": reason,
        "business_summary": summary,
    }


async def run_icp_classification(ctx: JobContext, mode: str = "sample", sample_size: int = 25) -> None:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        batch = conn.execute("SELECT * FROM batches WHERE id = ?", (ctx.batch_id,)).fetchone()
        if batch is None:
            raise RuntimeError("Batch not found.")
        icp_prompt = batch["icp_prompt"] or ""
        negative_icp = batch["negative_icp"] or ""

        if mode == "sample":
            companies = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM batch_companies
                    WHERE batch_id = ? AND domain_status = 'alive' AND icp_status = 'pending'
                    ORDER BY id ASC
                    LIMIT ?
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
                    WHERE batch_id = ? AND domain_status = 'alive' AND icp_status = 'pending'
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
    engine = "test mode (local heuristic)" if dry_run else f"OpenRouter ({settings.openrouter_model})"
    await ctx.set_total(len(companies), f"Qualifying {mode_label} via {engine}...")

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
                        res = _simulate_icp(comp, icp_prompt, negative_icp)
                        await asyncio.sleep(0.02)
                    else:
                        res = await _classify_via_openrouter(client, comp, icp_prompt, negative_icp)

                    icp_status = "approved" if res["is_icp"] else "rejected"
                    if res["is_icp"]:
                        approved_count += 1
                    else:
                        rejected_count += 1

                    now = utc_now_iso()
                    with db_session() as conn:
                        conn.execute(
                            """
                            UPDATE batch_companies
                            SET icp_status = ?, icp_score = ?, icp_reason = ?,
                                business_summary = ?, sample_selected = CASE WHEN ? = 1 THEN 1 ELSE sample_selected END,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                icp_status,
                                int(res["confidence"]),
                                res["reason"],
                                res["business_summary"],
                                1 if mode == "sample" else 0,
                                now,
                                int(comp["id"]),
                            ),
                        )
                        if icp_status == "rejected":
                            conn.execute(
                                """
                                UPDATE leads
                                SET delivery_status = 'excluded_icp', updated_at = ?
                                WHERE company_id = ? AND dedup_status = 'active' AND delivery_status = 'candidate'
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
