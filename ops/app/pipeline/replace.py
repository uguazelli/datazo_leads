from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from app.db import utc_now_iso
from app.pipeline.export import export_to_google_sheets

_EMAIL_FIND_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def parse_bounced_emails(raw_text: str) -> list[str]:
    if not raw_text:
        return []
    found = _EMAIL_FIND_RE.findall(raw_text)
    seen: set[str] = set()
    unique: list[str] = []
    for email in found:
        low = email.strip().lower()
        if low not in seen:
            seen.add(low)
            unique.append(low)
    return unique


def _plan_replacements(
    conn: sqlite3.Connection, batch_id: int, bounced_emails: list[str]
) -> dict[str, Any]:
    batch = conn.execute(
        "SELECT id, max_per_domain, sheet_url FROM batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise ValueError("Pedido não encontrado.")

    max_per_domain = max(1, int(batch["max_per_domain"]))

    # Match delivered leads in this batch
    bounced_leads: list[dict[str, Any]] = []
    matched_emails: set[str] = set()
    already_bounced: list[str] = []
    unmatched_emails: list[str] = []

    for email in bounced_emails:
        row = conn.execute(
            """
            SELECT * FROM leads
            WHERE batch_id = ? AND email = ?
            ORDER BY CASE WHEN delivery_status = 'delivered' THEN 0 ELSE 1 END, id ASC
            LIMIT 1
            """,
            (batch_id, email),
        ).fetchone()
        if row is None:
            unmatched_emails.append(email)
        elif row["delivery_status"] == "bounced":
            already_bounced.append(email)
        elif row["delivery_status"] == "delivered":
            bounced_leads.append(dict(row))
            matched_emails.add(email)
        else:
            unmatched_emails.append(email)

    # Current delivered count per domain AFTER removing matched bounced leads
    delivered_rows = conn.execute(
        """
        SELECT id, domain FROM leads
        WHERE batch_id = ? AND delivery_status = 'delivered'
        """,
        (batch_id,),
    ).fetchall()
    bounced_ids = {int(l["id"]) for l in bounced_leads}
    domain_counts: dict[str, int] = {}
    for r in delivered_rows:
        if int(r["id"]) in bounced_ids:
            continue
        d = r["domain"] or "__nodomain__"
        domain_counts[d] = domain_counts.get(d, 0) + 1

    # Global hard bounce blacklist (excluding ones just matched here which are handled)
    global_bounced: set[str] = {
        r["email"]
        for r in conn.execute("SELECT email FROM email_cache WHERE hard_bounced = 1").fetchall()
    }

    # Fetch clean reserve pool ordered by best quality
    reserve_rows = conn.execute(
        """
        SELECT l.*, COALESCE(c.icp_score, 0) AS icp_score
        FROM leads l
        LEFT JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = ?
          AND l.delivery_status = 'reserve'
          AND l.dedup_status = 'active'
          AND l.email_status IN ('verified', 'catch_all_safe')
        ORDER BY icp_score DESC, l.seniority_rank ASC,
                 CASE WHEN l.email_status = 'verified' THEN 0 ELSE 1 END ASC,
                 l.id ASC
        """,
        (batch_id,),
    ).fetchall()

    needed = len(bounced_leads)
    chosen: list[dict[str, Any]] = []
    for r in reserve_rows:
        if len(chosen) >= needed:
            break
        email = r["email"]
        if email in global_bounced or email in matched_emails:
            continue
        domain = r["domain"] or "__nodomain__"
        cnt = domain_counts.get(domain, 0)
        if cnt >= max_per_domain:
            continue
        domain_counts[domain] = cnt + 1
        chosen.append(dict(r))

    pairs: list[dict[str, Any]] = []
    for idx, b_lead in enumerate(bounced_leads):
        rep = chosen[idx] if idx < len(chosen) else None
        pairs.append({
            "bounced_lead_id": int(b_lead["id"]),
            "bounced_email": b_lead["email"],
            "bounced_name": b_lead["clean_full_name"],
            "bounced_company": b_lead["clean_company"],
            "bounced_domain": b_lead["domain"],
            "replacement_lead_id": int(rep["id"]) if rep else None,
            "replacement_email": rep["email"] if rep else "",
            "replacement_name": rep["clean_full_name"] if rep else "",
            "replacement_company": rep["clean_company"] if rep else "",
            "replacement_domain": rep["domain"] if rep else "",
            "replacement_title": rep["clean_title"] if rep else "",
            "replacement_signal": rep["buying_signal"] if rep else "",
        })

    return {
        "max_per_domain": max_per_domain,
        "input_count": len(bounced_emails),
        "matched_count": len(bounced_leads),
        "replacements_available": len(chosen),
        "shortfall": max(0, len(bounced_leads) - len(chosen)),
        "already_bounced": already_bounced,
        "unmatched_emails": unmatched_emails,
        "pairs": pairs,
    }


def preview_replacements(
    conn: sqlite3.Connection, batch_id: int, bounced_emails: list[str]
) -> dict[str, Any]:
    return _plan_replacements(conn, batch_id, bounced_emails)


def commit_replacements(
    conn: sqlite3.Connection,
    batch_id: int,
    bounced_emails: list[str],
    sync_sheets: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    plan = _plan_replacements(conn, batch_id, bounced_emails)
    now = utc_now_iso()

    for pair in plan["pairs"]:
        b_id = int(pair["bounced_lead_id"])
        b_email = pair["bounced_email"]
        r_id = pair["replacement_lead_id"]
        r_email = pair["replacement_email"]

        # Mark lead as bounced in batch
        conn.execute(
            """
            UPDATE leads
            SET delivery_status = 'bounced',
                email_status = 'hard_bounced',
                replaced_by_lead_id = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (r_id, now, b_id),
        )

        # Permanently blacklist in global email_cache
        conn.execute(
            """
            INSERT INTO email_cache (
                email, mv_status, mv_raw_json, bb_status, bb_raw_json,
                final_status, hard_bounced, verified_at
            ) VALUES (?, 'invalid', ?, '', '{}', 'hard_bounced', 1, ?)
            ON CONFLICT(email) DO UPDATE SET
                final_status = 'hard_bounced',
                hard_bounced = 1,
                verified_at = excluded.verified_at
            """,
            (b_email, json.dumps({"reason": "hard_bounce_reported"}), now),
        )

        # Promote replacement lead from reserve
        if r_id is not None:
            conn.execute(
                """
                UPDATE leads
                SET delivery_status = 'delivered',
                    delivered_at = ?,
                    replaces_lead_id = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, b_id, now, int(r_id)),
            )

        conn.execute(
            """
            INSERT INTO replacement_events (
                batch_id, bounced_lead_id, bounced_email,
                replacement_lead_id, replacement_email, synced_to_sheets, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (batch_id, b_id, b_email, r_id, r_email, now),
        )

    sheets_result = None
    if sync_sheets and plan["matched_count"] > 0:
        batch = conn.execute("SELECT sheet_url FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if batch and batch["sheet_url"]:
            sheets_result = export_to_google_sheets(
                conn, batch_id, batch["sheet_url"], dry_run=dry_run
            )

    return {
        **plan,
        "committed": True,
        "sheets_result": sheets_result,
    }
