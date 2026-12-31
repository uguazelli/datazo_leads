from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from typing import Any

import httpx

from app.config import settings
from app.db import get_batch_stats, utc_now_iso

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
    "business_summary": "business_summary",
    "icp_score": "icp_score",
}


def _escape_profile(row: sqlite3.Row | dict[str, Any]) -> str:
    parts: list[str] = []
    if row["employees"]:
        parts.append(f"{row['employees']} employees")
    loc = ", ".join(p for p in (row["city"], row["state"], row["country"]) if p)
    if loc:
        parts.append(loc)
    if row["industry"]:
        parts.append(str(row["industry"]))
    return " · ".join(parts)


def fetch_export_leads(conn: sqlite3.Connection, batch_id: int, scope: str = "delivered") -> list[sqlite3.Row]:
    if scope == "reserve":
        where = "l.delivery_status = 'reserve'"
    elif scope == "replacements":
        where = "l.replaces_lead_id IS NOT NULL"
    elif scope == "all_valid":
        where = "l.delivery_status IN ('delivered', 'reserve')"
    else:
        where = "l.delivery_status = 'delivered'"

    return conn.execute(
        f"""
        SELECT l.*,
               COALESCE(c.business_summary, '') AS business_summary,
               COALESCE(c.icp_score, '') AS icp_score
        FROM leads l
        LEFT JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = ? AND {where}
        ORDER BY COALESCE(c.icp_score, 0) DESC, l.seniority_rank ASC, l.id ASC
        """,
        (batch_id,),
    ).fetchall()


def _lead_to_csv_row(row: sqlite3.Row | dict[str, Any]) -> list[Any]:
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
    ]


def build_csv(conn: sqlite3.Connection, batch_id: int, scope: str = "delivered") -> str:
    rows = fetch_export_leads(conn, batch_id, scope=scope)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for row in rows:
        writer.writerow(_lead_to_csv_row(row))
    return buf.getvalue()


def save_csv_to_output(conn: sqlite3.Connection, batch_id: int, scope: str = "delivered") -> dict[str, Any]:
    batch = conn.execute("SELECT name FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    rows = fetch_export_leads(conn, batch_id, scope=scope)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for row in rows:
        writer.writerow(_lead_to_csv_row(row))

    safe_name = (
        "".join(c if c.isalnum() or c in "-_" else "_" for c in batch["name"]).strip("_")
        or f"batch_{batch_id}"
    )
    stamp = utc_now_iso().replace(":", "").replace("-", "")
    filename = f"datazo_{safe_name}_{scope}_{stamp}.csv"
    out_file = settings.output_path / filename
    out_file.write_text(buf.getvalue(), encoding="utf-8-sig")

    return {
        "filename": filename,
        "path": str(out_file),
        "scope": scope,
        "rows_written": len(rows),
        "message": f"Saved {len(rows)} row(s) to ops/output/{filename}",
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
    conn: sqlite3.Connection,
    batch_id: int,
    sheet_url_or_id: str,
    dry_run: bool,
) -> dict[str, Any]:
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Pedido não encontrado.")

    target = sheet_url_or_id.strip() or (batch["sheet_url"] or "").strip()
    sheet_id = extract_sheet_id(target)
    if not sheet_id:
        raise ValueError("URL ou ID do Google Sheets inválido.")

    leads = fetch_export_leads(conn, batch_id, scope="delivered")
    stats = get_batch_stats(conn, batch_id)
    repl_rows = conn.execute(
        "SELECT bounced_email, replacement_email, created_at FROM replacement_events WHERE batch_id = ? ORDER BY id ASC",
        (batch_id,),
    ).fetchall()

    if dry_run:
        return {
            "dry_run": True,
            "sheet_id": sheet_id,
            "tabs_updated": ["Approved Leads", "Summary & QA", "Replacement Log"],
            "rows_written": len(leads),
            "replacement_rows": len(repl_rows),
            "message": f"[DRY-RUN] Simulou envio de {len(leads)} leads para a planilha {sheet_id}.",
        }

    sa_path = settings.sa_file_path
    if not sa_path.is_file():
        raise RuntimeError(
            f"Arquivo de credenciais Google Service Account não encontrado em {sa_path}."
        )

    import gspread
    from google.oauth2.service_account import Credentials

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(str(sa_path), scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(sheet_id)

    # 1. Approved Leads tab
    ws_leads = _get_or_create_worksheet(sh, "Approved Leads", rows=max(len(leads) + 20, 100), cols=len(CSV_HEADERS))
    lead_values = [CSV_HEADERS] + [_lead_to_csv_row(r) for r in leads]
    ws_leads.clear()
    ws_leads.update(range_name="A1", values=lead_values)

    # 2. Summary & QA tab
    ws_summary = _get_or_create_worksheet(sh, "Summary & QA", rows=40, cols=4)
    summary_values = [
        ["Métrica", "Valor"],
        ["Pedido", batch["name"]],
        ["Atualizado em (UTC)", utc_now_iso()],
        ["Meta de leads", batch["target_count"]],
        ["Limite por domínio", batch["max_per_domain"]],
        ["BounceBan em catch-all", "Sim" if batch["use_bounceban"] else "Não"],
        ["Linhas brutas importadas", stats["raw_rows"]],
        ["Leads únicos ativos", stats["active_leads"]],
        ["Duplicados removidos", stats["duplicates"]],
        ["Domínios únicos", stats["unique_domains"]],
        ["Domínios ativos", stats["domains_alive"]],
        ["Domínios mortos/estacionados", stats["domains_dead"]],
        ["Empresas aprovadas (ICP)", stats["icp_approved"]],
        ["Empresas rejeitadas (ICP)", stats["icp_rejected"]],
        ["E-mails válidos", stats["emails_verified"]],
        ["Catch-all seguros (BounceBan)", stats["emails_catch_all_safe"]],
        ["Catch-all não verificados", stats["emails_catch_all_unverified"]],
        ["E-mails inválidos", stats["emails_invalid"]],
        ["Entregues", stats["delivered"]],
        ["Pool de Reserva", stats["reserve"]],
        ["Hard Bounces reportados", stats["bounced"]],
        ["Reposições realizadas", stats["replacements_done"]],
    ]
    ws_summary.clear()
    ws_summary.update(range_name="A1", values=summary_values)

    # 3. Replacement Log tab
    ws_repl = _get_or_create_worksheet(sh, "Replacement Log", rows=max(len(repl_rows) + 20, 50), cols=4)
    repl_values = [["Bounced Email", "Replacement Email", "Replaced At (UTC)"]] + [
        [r["bounced_email"], r["replacement_email"], r["created_at"]] for r in repl_rows
    ]
    ws_repl.clear()
    ws_repl.update(range_name="A1", values=repl_values)

    conn.execute(
        "UPDATE replacement_events SET synced_to_sheets = 1 WHERE batch_id = ?",
        (batch_id,),
    )
    conn.execute(
        "UPDATE batches SET sheet_url = ?, updated_at = ? WHERE id = ?",
        (target, utc_now_iso(), batch_id),
    )

    return {
        "dry_run": False,
        "sheet_id": sheet_id,
        "tabs_updated": ["Approved Leads", "Summary & QA", "Replacement Log"],
        "rows_written": len(leads),
        "replacement_rows": len(repl_rows),
        "message": f"{len(leads)} leads enviados para o Google Sheets com sucesso.",
    }


def _map_lead_payload(row: sqlite3.Row, mapping: dict[str, str]) -> dict[str, Any]:
    row_dict = dict(row)
    row_dict["company_profile"] = _escape_profile(row)
    active_map = mapping if mapping else DEFAULT_WEBHOOK_MAPPING
    out: dict[str, Any] = {}
    for target_key, source_col in active_map.items():
        if source_col in row_dict:
            out[target_key] = row_dict[source_col]
        else:
            out[target_key] = ""
    return out


async def export_to_webhook(
    conn: sqlite3.Connection,
    batch_id: int,
    webhook_url: str,
    field_mapping: dict[str, str] | None,
    dry_run: bool,
) -> dict[str, Any]:
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("Pedido não encontrado.")

    target_url = (webhook_url or "").strip() or (batch["webhook_url"] or "").strip()
    if not target_url.startswith(("http://", "https://")):
        raise ValueError("URL de Webhook inválida (precisa começar com http:// ou https://).")

    stored_map: dict[str, str] = {}
    try:
        stored_map = json.loads(batch["field_mapping_json"] or "{}")
    except json.JSONDecodeError:
        stored_map = {}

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

    # Save webhook URL and mapping on the batch for reuse
    conn.execute(
        "UPDATE batches SET webhook_url = ?, field_mapping_json = ?, updated_at = ? WHERE id = ?",
        (target_url, json.dumps(active_mapping, ensure_ascii=False), utc_now_iso(), batch_id),
    )

    if dry_run:
        return {
            "dry_run": True,
            "webhook_url": target_url,
            "total": len(mapped_records),
            "sample_payload": {**payload, "leads": mapped_records[:3]},
            "message": f"[DRY-RUN] Simulou POST de {len(mapped_records)} leads para {target_url}.",
        }

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        resp = await client.post(target_url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Webhook retornou HTTP {resp.status_code}: {resp.text[:240]}")
        return {
            "dry_run": False,
            "webhook_url": target_url,
            "http_status": resp.status_code,
            "total": len(mapped_records),
            "message": f"{len(mapped_records)} leads enviados via Webhook (HTTP {resp.status_code}).",
        }
