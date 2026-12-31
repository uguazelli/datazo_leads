from __future__ import annotations

import sqlite3
from typing import Any

from app.db import utc_now_iso
from app.job_runner import JobContext
from app.db import db_session
from app.pipeline.signals import enrich_signals_for_batch

DELIVERABLE_EMAIL_STATUSES = ("verified", "catch_all_safe")
APPROVED_ICP_STATUSES = ("approved", "manual_approved")


def allocate_batch_leads(conn: sqlite3.Connection, batch_id: int) -> dict[str, int]:
    """
    Applies strict max_per_domain cap on deliverable leads and splits into:
      - delivered (up to target_count)
      - reserve (valid surplus + extra contacts beyond domain cap for bounce replacements)
      - excluded_icp / excluded_email / excluded_dup
    Preserves already-bounced rows and previously delivered rows when re-run safely.
    """
    batch = conn.execute(
        "SELECT target_count, max_per_domain FROM batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise ValueError(f"Pedido {batch_id} não encontrado.")

    target_count = max(1, int(batch["target_count"]))
    max_per_domain = max(1, int(batch["max_per_domain"]))
    now = utc_now_iso()

    # Keep track of any leads already marked bounced or delivered before recomputing
    existing_delivered_rows = conn.execute(
        """
        SELECT domain FROM leads
        WHERE batch_id = ? AND delivery_status = 'delivered'
        """,
        (batch_id,),
    ).fetchall()
    delivered_per_domain: dict[str, int] = {}
    delivered_total = 0
    for r in existing_delivered_rows:
        d = r["domain"] or "__nodomain__"
        delivered_per_domain[d] = delivered_per_domain.get(d, 0) + 1
        delivered_total += 1

    # Exclude duplicates, dead domains, rejected ICP, and undeliverable emails
    # (never override 'delivered' or 'bounced')
    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_dup', updated_at = ?
        WHERE batch_id = ? AND dedup_status != 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
        """,
        (now, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_domain', updated_at = ?
        WHERE batch_id = ? AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND company_id IN (
              SELECT id FROM batch_companies WHERE batch_id = ? AND domain_status IN ('dead', 'parked')
          )
        """,
        (now, batch_id, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_icp', updated_at = ?
        WHERE batch_id = ? AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND company_id IN (
              SELECT id FROM batch_companies WHERE batch_id = ? AND icp_status IN ('rejected', 'manual_rejected')
          )
        """,
        (now, batch_id, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_email', updated_at = ?
        WHERE batch_id = ? AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND email_status NOT IN ('verified', 'catch_all_safe', 'pending')
        """,
        (now, batch_id),
    )

    # Fetch all eligible unallocated leads (candidate or reserve) ordered by best quality first
    candidates = conn.execute(
        """
        SELECT l.id, l.domain, l.email_status, l.seniority_rank, COALESCE(c.icp_score, 0) AS icp_score
        FROM leads l
        JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = ?
          AND l.dedup_status = 'active'
          AND l.email_status IN ('verified', 'catch_all_safe')
          AND c.domain_status = 'alive'
          AND c.icp_status IN ('approved', 'manual_approved')
          AND l.delivery_status IN ('candidate', 'reserve', 'excluded_email', 'excluded_icp')
        ORDER BY
            icp_score DESC,
            l.seniority_rank ASC,
            CASE WHEN l.email_status = 'verified' THEN 0 ELSE 1 END ASC,
            l.id ASC
        """,
        (batch_id,),
    ).fetchall()

    promoted = 0
    reserved = 0
    for row in candidates:
        domain = row["domain"] or "__nodomain__"
        current_dom_count = delivered_per_domain.get(domain, 0)
        if delivered_total < target_count and current_dom_count < max_per_domain:
            conn.execute(
                """
                UPDATE leads
                SET delivery_status = 'delivered',
                    delivered_at = COALESCE(delivered_at, ?),
                    updated_at = ?
                WHERE id = ?
                """,
                (now, now, int(row["id"])),
            )
            delivered_per_domain[domain] = current_dom_count + 1
            delivered_total += 1
            promoted += 1
        else:
            conn.execute(
                """
                UPDATE leads
                SET delivery_status = 'reserve', updated_at = ?
                WHERE id = ?
                """,
                (now, int(row["id"])),
            )
            reserved += 1

    return {
        "delivered_total": delivered_total,
        "newly_promoted": promoted,
        "reserve_total": reserved,
    }


async def run_allocate_and_signals(ctx: JobContext) -> None:
    await ctx.set_total(2, "Gerando sinais de compra e alocando entrega + pool de reserva...")
    with db_session() as conn:
        signals_updated = enrich_signals_for_batch(conn, ctx.batch_id)
    await ctx.advance(True, f"Sinais de compra atualizados em {signals_updated} leads válidos.")

    with db_session() as conn:
        res = allocate_batch_leads(conn, ctx.batch_id)
    await ctx.advance(
        True,
        f"Alocação concluída: {res['delivered_total']} em Entrega, {res['reserve_total']} no Pool de Reserva.",
    )
