from __future__ import annotations

import csv
import io
import re
from typing import Any

import httpx
import psycopg

from app.config import settings
from app.db import ensure_json, get_batch_stats, jsonb, to_iso, utc_now, utc_now_iso

CSV_HEADERS = [
    "Contact Name",
    "First Name",
    "Last Name",
    "Email",
    "Title",
    "Company",
    "Domain",
    "LinkedIn URL",
    "Email Status",
    "Buying Signal",
    "Signal Source",
    "Company Profile",
    "Business Summary",
    "ICP Score",
    "Signal Category",
    "Signal URL",
]

DEFAULT_WEBHOOK_MAPPING: dict[str, str] = {
    "contact_name": "clean_full_name",
    "first_name": "clean_first_name",
    "last_name": "clean_last_name",
    "email": "email",
    "title": "clean_title",
    "company": "clean_company",
    "domain": "domain",
    "linkedin_url": "linkedin_url",
    "email_status": "email_status",
    "buying_signal": "buying_signal",
    "signal_source": "signal_source",
    "signal_category": "signal_category",
    "signal_url": "signal_url",
    "business_summary": "business_summary",
    "icp_score": "icp_score",
}


def _escape_profile(row: dict[str, Any]) -> str:
    parts: list[str] = []
    if row.get("employees"):
        parts.append(f"{row['employees']} employees")
    loc = ", ".join(p for p in (row.get("city"), row.get("state"), row.get("country")) if p)
    if loc:
        parts.append(loc)
    if row.get("industry"):
        parts.append(str(row["industry"]))
    return " · ".join(parts)


def fetch_export_leads(
    conn: psycopg.Connection, batch_id: int, scope: str = "delivered"
) -> list[dict[str, Any]]:
    if scope == "reserve":
        where = "l.delivery_status = 'reserve'"
    elif scope == "replacements":
        where = "l.replaces_lead_id IS NOT NULL"
    elif scope == "all_valid":
        where = "l.delivery_status IN ('delivered', 'reserve')"
    else:
        where = "l.delivery_status = 'delivered'"

    rows = conn.execute(
        f"""
        SELECT l.*,
               COALESCE(c.business_summary, '') AS business_summary,
               c.icp_score AS icp_score
        FROM leads l
        LEFT JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = %s AND {where}
        ORDER BY COALESCE(c.icp_score, 0) DESC, l.seniority_rank ASC, l.id ASC
        """,
        (batch_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["icp_score"] = "" if d["icp_score"] is None else d["icp_score"]
        d["signal_url"] = d.get("signal_url") or ""
        d["signal_category"] = d.get("signal_category") or ""
        out.append(d)
    return out


def _lead_to_csv_row(row: dict[str, Any]) -> list[Any]:
    return [
        row["clean_full_name"],
        row["clean_first_name"],
        row["clean_last_name"],
        row["email"],
        row["clean_title"],
        row["clean_company"],
        row["domain"],
        row["linkedin_url"],
        row["email_status"],
        row["buying_signal"],
        row["signal_source"],
        _escape_profile(row),
        row["business_summary"],
        row["icp_score"],
        row.get("signal_category", ""),
        row.get("signal_url", ""),
    ]


def build_csv(conn: psycopg.Connection, batch_id: int, scope: str = "delivered") -> str:
    rows = fetch_export_leads(conn, batch_id, scope=scope)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for row in rows:
        writer.writerow(_lead_to_csv_row(row))
    return buf.getvalue()


QA_SUMMARY_HEADERS = ["Metric", "Value", "Notes"]

REJECTED_AUDIT_HEADERS = [
    "Record Type",
    "Company",
    "Domain",
    "Contact Name",
    "Email",
    "Stage",
    "Status",
    "Reason",
]


def _safe_batch_slug(name: str, batch_id: int) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name).strip("_") or f"batch_{batch_id}"


def build_qa_summary_rows(
    conn: psycopg.Connection, batch_id: int
) -> tuple[list[list[Any]], str]:
    batch = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")
    stats = get_batch_stats(conn, batch_id)
    verified_total = stats["emails_verified"] + stats["emails_catch_all_safe"]
    bad_email_total = stats["emails_invalid"] + stats["emails_risky"] + stats["emails_hard_bounced"]

    rows: list[list[Any]] = [
        ["Batch", batch["name"], ""],
        ["Generated at (UTC)", utc_now_iso(), ""],
        ["Target leads", batch["target_count"], f"Max {batch['max_per_domain']} per company"],
        ["BounceBan catch-all check", "Yes" if batch["use_bounceban"] else "No", ""],
        ["Signal language", batch.get("signal_language") or "en", ""],
        ["Raw rows imported", stats["raw_rows"], "Original Apollo CSV export"],
        ["Same-batch duplicates removed", stats["duplicates_same_batch"], "Email, LinkedIn, or name + domain"],
        ["Previously delivered to client (skipped)", stats["client_history_skipped"], f"{stats['client_companies_skipped']} whole companies skipped"],
        ["Unique leads reviewed", stats["active_leads"], "After deduplication and client memory"],
        ["Unique websites checked", stats["unique_domains"], "DNS and HTTP status"],
        ["Dead or parked websites removed", stats["domains_dead"], "Offline, timeout, or for-sale"],
        ["Live websites qualified", stats["domains_alive"], "Passed website check"],
        ["Off-ICP companies rejected (AI)", stats["icp_rejected"], "Filtered by homepage review"],
        ["Approved ICP companies", stats["icp_approved"], "Matched target profile"],
        ["Valid emails (Reoon safe)", stats["emails_verified"], "Confirmed deliverable"],
        ["Catch-all safe (BounceBan)", stats["emails_catch_all_safe"], "Recovered catch-all addresses"],
        ["Catch-all skipped", stats["emails_catch_all_unverified"], "Excluded when BounceBan is off"],
        ["Invalid or risky emails removed", bad_email_total, "Blocked to protect sender reputation"],
        ["Total deliverable emails", verified_total, "Safe to send"],
        ["Delivered to client", stats["delivered"], "Included in 01_client_leads CSV"],
        ["Backup reserve pool", stats["reserve"], "Held internally for bounce replacements"],
        ["Hard bounces reported", stats["bounced"], "Permanently blacklisted globally"],
        ["Replacements completed", stats["replacements_done"], "Swapped from reserve pool"],
    ]

    client_line = (
        f"- Previously delivered to client skipped: {stats['client_history_skipped']}"
        f" ({stats['client_companies_skipped']} companies skipped)\n"
        if stats["client_history_skipped"] > 0
        else ""
    )
    summary_text = (
        f"Lead List QA Summary — {batch['name']}\n"
        f"- Raw rows reviewed: {stats['raw_rows']}\n"
        f"- Same-batch duplicates removed: {stats['duplicates_same_batch']}\n"
        f"{client_line}"
        f"- Dead or parked websites removed: {stats['domains_dead']}\n"
        f"- Off-ICP companies rejected: {stats['icp_rejected']}\n"
        f"- Invalid, risky, or unverified catch-all emails removed: {bad_email_total + stats['emails_catch_all_unverified']}\n"
        f"- Final list delivered: {stats['delivered']} verified leads"
        + (f" (+ {stats['reserve']} backup leads reserved for free bounce replacements)" if stats["reserve"] else "")
    )
    return rows, summary_text


def build_qa_summary_csv(conn: psycopg.Connection, batch_id: int) -> str:
    rows, _ = build_qa_summary_rows(conn, batch_id)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(QA_SUMMARY_HEADERS)
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()


def build_rejected_audit_csv(conn: psycopg.Connection, batch_id: int) -> tuple[str, int]:
    """Internal audit CSV of every rejected/skipped company and excluded lead with reason."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(REJECTED_AUDIT_HEADERS)
    count = 0

    comp_rows = conn.execute(
        """
        SELECT clean_company_name, domain, domain_status, fail_reason, icp_status, icp_score, icp_reason
        FROM batch_companies
        WHERE batch_id = %s
          AND (domain_status IN ('dead', 'parked', 'skipped_client') OR icp_status IN ('rejected', 'manual_rejected'))
        ORDER BY domain_status DESC, icp_status ASC, domain ASC
        """,
        (batch_id,),
    ).fetchall()
    for c in comp_rows:
        if c["domain_status"] == "skipped_client":
            stage = "Client memory"
            status = "skipped_client"
            reason = c["fail_reason"] or "Company previously delivered to this client"
        elif c["domain_status"] in ("dead", "parked"):
            stage = "Website check"
            status = c["domain_status"]
            reason = c["fail_reason"] or "Site offline or parked"
        else:
            stage = "ICP qualification"
            status = c["icp_status"]
            score_note = f" (score {c['icp_score']}%)" if c["icp_score"] is not None else ""
            reason = f"{c['icp_reason'] or 'Did not match ICP'}{score_note}"
        writer.writerow(["Company", c["clean_company_name"], c["domain"], "", "", stage, status, reason])
        count += 1

    lead_rows = conn.execute(
        """
        SELECT l.clean_company, l.domain, l.clean_full_name, l.email,
               l.dedup_status, l.email_status, l.delivery_status, l.extra_json,
               COALESCE(c.fail_reason, '') AS domain_fail_reason,
               COALESCE(c.icp_reason, '') AS icp_reason
        FROM leads l
        LEFT JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = %s
          AND (l.delivery_status LIKE 'excluded_%%' OR l.delivery_status = 'bounced')
        ORDER BY l.delivery_status ASC, l.domain ASC, l.clean_full_name ASC
        """,
        (batch_id,),
    ).fetchall()

    for l in lead_rows:
        ds = l["delivery_status"]
        if ds == "excluded_client_history":
            stage = "Client memory"
            status = l["dedup_status"]
            extra = ensure_json(l.get("extra_json"), {})
            reason = str(extra.get("client_memory_reason") or "Previously delivered to this client")
        elif ds == "excluded_dup":
            stage = "Deduplication"
            status = l["dedup_status"]
            reason = f"Removed as {l['dedup_status'].replace('_', ' ')}"
        elif ds == "excluded_domain":
            stage = "Website check"
            status = "dead_or_parked"
            reason = l["domain_fail_reason"] or "Company website is offline or parked"
        elif ds == "excluded_icp":
            stage = "ICP qualification"
            status = "off_icp"
            reason = l["icp_reason"] or "Company did not match target ICP"
        elif ds == "bounced":
            stage = "Post-send bounce"
            status = "hard_bounced"
            reason = "Reported hard bounce (permanently blacklisted)"
        else:
            stage = "Email verification"
            status = l["email_status"]
            if status == "catch_all_unverified":
                reason = "Catch-all domain skipped (BounceBan off)"
            elif status == "hard_bounced":
                reason = "Previously hard-bounced (global blacklist)"
            elif status == "invalid":
                reason = "Invalid or undeliverable email"
            elif status == "risky":
                reason = "Risky or unknown verification result"
            else:
                reason = f"Excluded email status: {status}"
        writer.writerow(["Lead", l["clean_company"], l["domain"], l["clean_full_name"], l["email"], stage, status, reason])
        count += 1

    return buf.getvalue(), count


def save_csv_to_output(
    conn: psycopg.Connection, batch_id: int, scope: str = "delivered"
) -> dict[str, Any]:
    batch = conn.execute("SELECT name FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    safe_name = _safe_batch_slug(batch["name"], batch_id)
    stamp = utc_now_iso().replace(":", "").replace("-", "").replace("+", "_")

    if scope == "qa_summary":
        csv_text = build_qa_summary_csv(conn, batch_id)
        rows_written = len(build_qa_summary_rows(conn, batch_id)[0])
        filename = f"datazo_{safe_name}_qa_summary_{stamp}.csv"
    elif scope == "rejected_audit":
        csv_text, rows_written = build_rejected_audit_csv(conn, batch_id)
        filename = f"datazo_{safe_name}_rejected_audit_{stamp}.csv"
    else:
        rows = fetch_export_leads(conn, batch_id, scope=scope)
        csv_text = build_csv(conn, batch_id, scope=scope)
        rows_written = len(rows)
        filename = f"datazo_{safe_name}_{scope}_{stamp}.csv"

    out_file = settings.output_path / filename
    out_file.write_text(csv_text, encoding="utf-8-sig")

    return {
        "filename": filename,
        "path": str(out_file),
        "scope": scope,
        "rows_written": rows_written,
        "message": f"Saved {rows_written} row(s) to ops/output/{filename}",
    }


def save_delivery_pack_to_output(conn: psycopg.Connection, batch_id: int) -> dict[str, Any]:
    batch = conn.execute("SELECT name FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    safe_name = _safe_batch_slug(batch["name"], batch_id)
    stamp = utc_now_iso().replace(":", "").replace("-", "").replace("+", "_")
    pack_dir = settings.output_path / f"{safe_name}_{stamp}"
    pack_dir.mkdir(parents=True, exist_ok=True)

    client_rows = fetch_export_leads(conn, batch_id, scope="delivered")
    client_csv = build_csv(conn, batch_id, scope="delivered")
    client_file = f"01_client_leads_{safe_name}.csv"
    (pack_dir / client_file).write_text(client_csv, encoding="utf-8-sig")

    qa_rows, summary_text = build_qa_summary_rows(conn, batch_id)
    qa_csv = build_qa_summary_csv(conn, batch_id)
    qa_file = f"02_client_qa_summary_{safe_name}.csv"
    (pack_dir / qa_file).write_text(qa_csv, encoding="utf-8-sig")

    rejected_csv, rejected_count = build_rejected_audit_csv(conn, batch_id)
    rejected_file = f"03_internal_rejected_audit_{safe_name}.csv"
    (pack_dir / rejected_file).write_text(rejected_csv, encoding="utf-8-sig")

    folder_label = f"ops/output/{pack_dir.name}"
    return {
        "folder": folder_label,
        "folder_path": str(pack_dir),
        "summary_text": summary_text,
        "files": [
            {"filename": client_file, "label": "Send to client", "rows": len(client_rows), "scope": "delivered"},
            {"filename": qa_file, "label": "Send to client", "rows": len(qa_rows), "scope": "qa_summary"},
            {"filename": rejected_file, "label": "Keep internal (do not send)", "rows": rejected_count, "scope": "rejected_audit"},
        ],
        "message": f"Saved 3 files to {folder_label}/",
    }


def extract_sheet_id(sheet_url_or_id: str) -> str:
    raw = (sheet_url_or_id or "").strip()
    if not raw:
        return ""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9\-_]+)", raw)
    if match:
        return match.group(1)
    if re.fullmatch(r"[a-zA-Z0-9\-_]{20,}", raw):
        return raw
    return ""


def _get_or_create_worksheet(spreadsheet, title: str, rows: int = 100, cols: int = 20):
    try:
        return spreadsheet.worksheet(title)
    except Exception:
        return spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)


def export_to_google_sheets(
    conn: psycopg.Connection,
    batch_id: int,
    sheet_url_or_id: str,
    dry_run: bool,
) -> dict[str, Any]:
    batch = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    target = sheet_url_or_id.strip() or (batch["sheet_url"] or "").strip()
    sheet_id = extract_sheet_id(target)
    if not sheet_id:
        raise ValueError("Invalid Google Sheet URL or ID.")

    leads = fetch_export_leads(conn, batch_id, scope="delivered")
    stats = get_batch_stats(conn, batch_id)
    repl_rows = conn.execute(
        "SELECT bounced_email, replacement_email, created_at FROM replacement_events WHERE batch_id = %s ORDER BY id ASC",
        (batch_id,),
    ).fetchall()

    if dry_run:
        return {
            "dry_run": True,
            "sheet_id": sheet_id,
            "tabs_updated": ["Approved Leads", "Summary & QA", "Replacement Log"],
            "rows_written": len(leads),
            "replacement_rows": len(repl_rows),
            "message": f"[Test mode] Simulated sending {len(leads)} leads to spreadsheet {sheet_id}.",
        }

    sa_path = settings.sa_file_path
    if not sa_path.is_file():
        raise RuntimeError(f"Google Service Account file not found at {sa_path}.")

    import gspread
    from google.oauth2.service_account import Credentials

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(str(sa_path), scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(sheet_id)

    ws_leads = _get_or_create_worksheet(sh, "Approved Leads", rows=max(len(leads) + 20, 100), cols=len(CSV_HEADERS))
    lead_values = [CSV_HEADERS] + [_lead_to_csv_row(r) for r in leads]
    ws_leads.clear()
    ws_leads.update(range_name="A1", values=lead_values)

    ws_summary = _get_or_create_worksheet(sh, "Summary & QA", rows=40, cols=4)
    summary_values = [
        ["Metric", "Value"],
        ["Batch", batch["name"]],
        ["Updated at (UTC)", utc_now_iso()],
        ["Target leads", batch["target_count"]],
        ["Max per domain", batch["max_per_domain"]],
        ["BounceBan on catch-all", "Yes" if batch["use_bounceban"] else "No"],
        ["Raw rows imported", stats["raw_rows"]],
        ["Same-batch duplicates removed", stats["duplicates_same_batch"]],
        ["Previously delivered to client (skipped)", stats["client_history_skipped"]],
        ["Unique active leads", stats["active_leads"]],
        ["Unique domains", stats["unique_domains"]],
        ["Live domains", stats["domains_alive"]],
        ["Dead / parked domains", stats["domains_dead"]],
        ["Companies approved (ICP)", stats["icp_approved"]],
        ["Companies rejected (ICP)", stats["icp_rejected"]],
        ["Valid emails", stats["emails_verified"]],
        ["Catch-all safe (BounceBan)", stats["emails_catch_all_safe"]],
        ["Catch-all skipped", stats["emails_catch_all_unverified"]],
        ["Invalid emails", stats["emails_invalid"]],
        ["Delivered", stats["delivered"]],
        ["Reserve pool", stats["reserve"]],
        ["Hard bounces reported", stats["bounced"]],
        ["Replacements completed", stats["replacements_done"]],
    ]
    ws_summary.clear()
    ws_summary.update(range_name="A1", values=summary_values)

    ws_repl = _get_or_create_worksheet(sh, "Replacement Log", rows=max(len(repl_rows) + 20, 50), cols=4)
    repl_values = [["Bounced Email", "Replacement Email", "Replaced At (UTC)"]] + [
        [r["bounced_email"], r["replacement_email"], to_iso(r["created_at"]) or ""] for r in repl_rows
    ]
    ws_repl.clear()
    ws_repl.update(range_name="A1", values=repl_values)

    conn.execute(
        "UPDATE replacement_events SET synced_to_sheets = TRUE WHERE batch_id = %s",
        (batch_id,),
    )
    conn.execute(
        "UPDATE batches SET sheet_url = %s, updated_at = %s WHERE id = %s",
        (target, utc_now(), batch_id),
    )

    return {
        "dry_run": False,
        "sheet_id": sheet_id,
        "tabs_updated": ["Approved Leads", "Summary & QA", "Replacement Log"],
        "rows_written": len(leads),
        "replacement_rows": len(repl_rows),
        "message": f"Sent {len(leads)} leads to Google Sheets.",
    }


def _map_lead_payload(row: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    row_dict = dict(row)
    row_dict["company_profile"] = _escape_profile(row)
    active_map = mapping if mapping else DEFAULT_WEBHOOK_MAPPING
    out: dict[str, Any] = {}
    for target_key, source_col in active_map.items():
        out[target_key] = row_dict.get(source_col, "")
    return out


async def export_to_webhook(
    conn: psycopg.Connection,
    batch_id: int,
    webhook_url: str,
    field_mapping: dict[str, str] | None,
    dry_run: bool,
) -> dict[str, Any]:
    batch = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    target_url = (webhook_url or "").strip() or (batch["webhook_url"] or "").strip()
    if not target_url.startswith(("http://", "https://")):
        raise ValueError("Invalid webhook URL (must start with http:// or https://).")

    stored_map = ensure_json(batch.get("field_mapping_json"), {})
    active_mapping = field_mapping if field_mapping is not None else stored_map
    if not active_mapping:
        active_mapping = dict(DEFAULT_WEBHOOK_MAPPING)

    leads = fetch_export_leads(conn, batch_id, scope="delivered")
    mapped_records = [_map_lead_payload(r, active_mapping) for r in leads]
    payload = {
        "source": "datazo-ops",
        "batch_id": batch_id,
        "batch_name": batch["name"],
        "exported_at": utc_now_iso(),
        "total": len(mapped_records),
        "leads": mapped_records,
    }

    conn.execute(
        "UPDATE batches SET webhook_url = %s, field_mapping_json = %s, updated_at = %s WHERE id = %s",
        (target_url, jsonb(active_mapping), utc_now(), batch_id),
    )

    if dry_run:
        return {
            "dry_run": True,
            "webhook_url": target_url,
            "total": len(mapped_records),
            "sample_payload": {**payload, "leads": mapped_records[:3]},
            "message": f"[Test mode] Simulated POST of {len(mapped_records)} leads to {target_url}.",
        }

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        resp = await client.post(target_url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Webhook returned HTTP {resp.status_code}: {resp.text[:240]}")
        return {
            "dry_run": False,
            "webhook_url": target_url,
            "http_status": resp.status_code,
            "total": len(mapped_records),
            "message": f"Sent {len(mapped_records)} leads to webhook (HTTP {resp.status_code}).",
        }
