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

_SYSTEM_PROMPT = """Você é um analista de qualificação B2B rigoroso.
Sua tarefa é ler as informações da homepage de uma empresa e decidir se ela pertence ao ICP (Ideal Customer Profile) do cliente.
Responda APENAS com um objeto JSON válido com exatamente estas chaves:
{
  "is_icp": true ou false,
  "confidence": número inteiro de 0 a 100,
  "reason": "1 frase curta e objetiva em português explicando o motivo",
  "business_summary": "1 frase factual em português descrevendo o que a empresa vende/faz (útil como contexto comercial)"
}
Sem markdown, sem texto fora do JSON."""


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
                "reason": f"Fora do ICP: corresponde a critério negativo ('{term}').",
                "business_summary": f"Atua com foco em {comp.get('industry') or 'segmento excluído'}.",
            }
    if any(k in blob for k in builtin_off_icp):
        return {
            "is_icp": False,
            "confidence": 85,
            "reason": "Fora do ICP: segmento B2C/institucional sem aderência ao perfil alvo (simulado).",
            "business_summary": f"{comp.get('clean_company_name') or comp['domain']} atua no setor de {comp.get('industry') or 'varejo local'}.",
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
            "reason": f"Aderente ao ICP: oferta e porte compatíveis no setor {ind} (simulado).",
            "business_summary": f"{comp.get('clean_company_name') or comp['domain']} oferece serviços/tecnologia de {ind} para empresas.",
        }
    return {
        "is_icp": False,
        "confidence": 64,
        "reason": "Baixa aderência ao ICP: homepage sem sinais claros do perfil desejado (simulado).",
        "business_summary": f"{comp.get('clean_company_name') or comp['domain']} atua em nicho genérico.",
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
            "OPENROUTER_API_KEY não configurada no .env. Ative o modo DRY-RUN ou configure a chave."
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
        f"ICP Desejado:\n{icp_prompt or 'Empresas B2B com site ativo'}\n\n"
        f"Critérios Negativos (excluir se bater):\n{negative_icp or 'Nenhum especificado'}\n\n"
        f"Empresa: {comp.get('clean_company_name') or comp['domain']}\n"
        f"Domínio: {comp['domain']}\n"
        f"Setor (Apollo): {comp.get('industry') or 'Não informado'}\n"
        f"Porte (Apollo): {comp.get('employees') or 'Não informado'}\n"
        f"Título do site: {comp.get('page_title') or 'N/A'}\n"
        f"Texto da homepage:\n{excerpt or '(Site protegido por WAF — avalie usando nome, domínio e setor)'}"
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
            raise RuntimeError("Pedido não encontrado.")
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
        await ctx.set_total(0, "Nenhuma empresa pendente para classificação de ICP.")
        return

    if not dry_run and not settings.openrouter_api_key.strip():
        raise RuntimeError(
            "OPENROUTER_API_KEY não configurada no .env. Configure sua chave ou ative o modo DRY-RUN."
        )

    mode_label = f"amostra ({len(companies)})" if mode == "sample" else f"lote completo ({len(companies)})"
    engine = "DRY-RUN (heurística local)" if dry_run else f"OpenRouter ({settings.openrouter_model})"
    await ctx.set_total(len(companies), f"Classificando ICP — {mode_label} via {engine}...")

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
                        message=f"{comp['domain']} -> {'APROVADA' if res['is_icp'] else 'REJEITADA'} ({res['confidence']}%)",
                    )
                except Exception as exc:
                    await ctx.advance(
                        succeeded=False,
                        message=f"{comp['domain']} -> erro IA: {exc}",
                    )

        await asyncio.gather(*(_worker(c) for c in companies))

    await ctx.log(f"ICP concluído: {approved_count} aprovadas, {rejected_count} rejeitadas.")
