from __future__ import annotations

import psycopg

from app.db import db_session, ensure_json, jsonb, utc_now
from app.job_runner import JobContext
from app.pipeline.client_memory import (
    _sync_skipped_client_companies,
    load_client_memory,
    record_delivered_leads,
)
from app.pipeline.signal_fetchers import enrich_company_signals_for_batch
from app.pipeline.signals import enrich_signals_for_batch

DELIVERABLE_EMAIL_STATUSES = ("verified", "catch_all_safe")
APPROVED_ICP_STATUSES = ("approved", "manual_approved")


def allocate_batch_leads(conn: psycopg.Connection, batch_id: int) -> dict[str, int]:
    """
    Applies client memory double-guard + strict max_per_domain cap on deliverable leads:
      - delivered (up to target_count), persisted to client_delivered_history
      - reserve (valid surplus + extra contacts beyond domain cap for bounce replacements)
      - excluded_client_history / excluded_icp / excluded_email / excluded_domain / excluded_dup
    Preserves already-bounced rows and previously delivered rows when re-run safely.
    """
    batch = conn.execute(
        "SELECT client_id, target_count, max_per_domain FROM batches WHERE id = %s",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise ValueError(f"Batch {batch_id} not found.")

    target_count = max(1, int(batch["target_count"]))
    max_per_domain = max(1, int(batch["max_per_domain"]))
    client_id = batch.get("client_id")
    now = utc_now()

    memory = (
        load_client_memory(conn, int(client_id), exclude_batch_id=batch_id)
        if client_id is not None
        else None
    )

    # Track already-delivered rows inside this batch
    existing_delivered_rows = conn.execute(
        """
        SELECT domain FROM leads
        WHERE batch_id = %s AND delivery_status = 'delivered'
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
    # (never override 'delivered', 'bounced', or 'excluded_client_history')
    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_dup', updated_at = %s
        WHERE batch_id = %s
          AND dedup_status IN ('duplicate_email', 'duplicate_linkedin', 'duplicate_person')
          AND delivery_status NOT IN ('delivered', 'bounced')
        """,
        (now, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_domain', updated_at = %s
        WHERE batch_id = %s AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND company_id IN (
              SELECT id FROM batch_companies WHERE batch_id = %s AND domain_status IN ('dead', 'parked')
          )
        """,
        (now, batch_id, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_icp', updated_at = %s
        WHERE batch_id = %s AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND company_id IN (
              SELECT id FROM batch_companies WHERE batch_id = %s AND icp_status IN ('rejected', 'manual_rejected')
          )
        """,
        (now, batch_id, batch_id),
    )

    conn.execute(
        """
        UPDATE leads
        SET delivery_status = 'excluded_email', updated_at = %s
        WHERE batch_id = %s AND dedup_status = 'active'
          AND delivery_status NOT IN ('delivered', 'bounced')
          AND email_status NOT IN ('verified', 'catch_all_safe', 'pending')
        """,
        (now, batch_id),
    )

    candidates = conn.execute(
        """
        SELECT l.id, l.email, l.linkedin_url, l.domain, l.clean_full_name,
               l.email_status, l.seniority_rank, l.extra_json,
               COALESCE(c.icp_score, 0) AS icp_score
        FROM leads l
        JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = %s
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
    client_skipped = 0

    for row in candidates:
        lid = int(row["id"])
        domain = row["domain"] or "__nodomain__"

        # Double-guard against concurrent batches of the same client
        effective_domain_cap = max_per_domain
        if memory is not None:
            p_reason = memory.check_person(
                row["email"], row["linkedin_url"], row["domain"], row["clean_full_name"]
            )
            if p_reason:
                extra = ensure_json(row["extra_json"], {})
                extra["client_memory_reason"] = p_reason
                conn.execute(
                    """
                    UPDATE leads
                    SET dedup_status = 'duplicate_client_lead',
                        delivery_status = 'excluded_client_history',
                        extra_json = %s,
                        updated_at = %s
                    WHERE id = %s
                    """,
                    (jsonb(extra), now, lid),
                )
                client_skipped += 1
                continue

            if domain != "__nodomain__":
                c_blocked, remaining_slots, c_reason = memory.check_company(domain, max_per_domain)
                if c_blocked:
                    extra = ensure_json(row["extra_json"], {})
                    extra["client_memory_reason"] = c_reason
                    conn.execute(
                        """
                        UPDATE leads
                        SET dedup_status = 'duplicate_client_company',
                            delivery_status = 'excluded_client_history',
                            extra_json = %s,
                            updated_at = %s
                        WHERE id = %s
                        """,
                        (jsonb(extra), now, lid),
                    )
                    client_skipped += 1
                    continue
                if memory.dedup_company_mode == "cumulative_cap":
                    effective_domain_cap = remaining_slots

        current_dom_count = delivered_per_domain.get(domain, 0)
        if delivered_total < target_count and current_dom_count < effective_domain_cap:
            conn.execute(
                """
                UPDATE leads
                SET delivery_status = 'delivered',
                    delivered_at = COALESCE(delivered_at, %s),
                    updated_at = %s
                WHERE id = %s
                """,
                (now, now, lid),
            )
            delivered_per_domain[domain] = current_dom_count + 1
            delivered_total += 1
            promoted += 1
        else:
            conn.execute(
                """
                UPDATE leads
                SET delivery_status = 'reserve', updated_at = %s
                WHERE id = %s
                """,
                (now, lid),
            )
            reserved += 1

    if client_skipped > 0:
        _sync_skipped_client_companies(conn, batch_id)

    recorded_history = record_delivered_leads(conn, batch_id)

    return {
        "delivered_total": delivered_total,
        "newly_promoted": promoted,
        "reserve_total": reserved,
        "client_skipped": client_skipped,
        "history_recorded": recorded_history,
    }


async def run_allocate_and_signals(ctx: JobContext) -> None:
    await ctx.set_total(3, "Step 1/3: Fetching live open jobs and ad signals for approved companies...")

    fetched_count = await enrich_company_signals_for_batch(ctx)
    if ctx.is_cancelled:
        return
    await ctx.advance(True, f"Refreshed deep signals for {fetched_count} approved companies.")

    with db_session() as conn:
        signals_updated = enrich_signals_for_batch(conn, ctx.batch_id)
    await ctx.advance(True, f"Step 2/3: Ranked concrete buying signals on {signals_updated} verified leads.")

    with db_session() as conn:
        res = allocate_batch_leads(conn, ctx.batch_id)
    skip_note = f", {res['client_skipped']} skipped (client memory)" if res["client_skipped"] else ""
    hist_note = f", {res['history_recorded']} saved to client memory" if res["history_recorded"] else ""
    await ctx.advance(
        True,
        f"Step 3/3: List ready — {res['delivered_total']} Delivered, {res['reserve_total']} Reserve{skip_note}{hist_note}.",
    )
