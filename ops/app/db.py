from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db_path(db_path: Path | str | None = None) -> Path:
    path = Path(db_path) if db_path is not None else settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = get_db_path(db_path)
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def db_session(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    default_icp_prompt TEXT NOT NULL DEFAULT '',
    default_negative_icp TEXT NOT NULL DEFAULT '',
    default_target_titles TEXT NOT NULL DEFAULT '',
    default_max_per_domain INTEGER NOT NULL DEFAULT 2,
    default_use_bounceban INTEGER NOT NULL DEFAULT 0,
    default_sheet_url TEXT NOT NULL DEFAULT '',
    default_webhook_url TEXT NOT NULL DEFAULT '',
    default_field_mapping_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    target_count INTEGER NOT NULL DEFAULT 500,
    icp_prompt TEXT NOT NULL DEFAULT '',
    negative_icp TEXT NOT NULL DEFAULT '',
    target_titles_json TEXT NOT NULL DEFAULT '[]',
    max_per_domain INTEGER NOT NULL DEFAULT 2,
    verify_buffer INTEGER NOT NULL DEFAULT 2,
    use_bounceban INTEGER NOT NULL DEFAULT 0,
    sheet_url TEXT NOT NULL DEFAULT '',
    webhook_url TEXT NOT NULL DEFAULT '',
    field_mapping_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'created',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS domains_cache (
    domain TEXT PRIMARY KEY,
    final_url TEXT NOT NULL DEFAULT '',
    http_status INTEGER,
    is_alive INTEGER NOT NULL DEFAULT 0,
    is_parked INTEGER NOT NULL DEFAULT 0,
    is_waf_protected INTEGER NOT NULL DEFAULT 0,
    fail_reason TEXT NOT NULL DEFAULT '',
    page_title TEXT NOT NULL DEFAULT '',
    homepage_text TEXT NOT NULL DEFAULT '',
    tech_stack_json TEXT NOT NULL DEFAULT '[]',
    mx_provider TEXT NOT NULL DEFAULT '',
    careers_url TEXT NOT NULL DEFAULT '',
    has_open_jobs INTEGER NOT NULL DEFAULT 0,
    jobs_snippet TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_cache (
    email TEXT PRIMARY KEY,
    mv_status TEXT NOT NULL DEFAULT '',
    mv_raw_json TEXT NOT NULL DEFAULT '{}',
    bb_status TEXT NOT NULL DEFAULT '',
    bb_raw_json TEXT NOT NULL DEFAULT '{}',
    final_status TEXT NOT NULL DEFAULT '',
    hard_bounced INTEGER NOT NULL DEFAULT 0,
    verified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batch_companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    domain TEXT NOT NULL,
    raw_company_name TEXT NOT NULL DEFAULT '',
    clean_company_name TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    employees TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    domain_status TEXT NOT NULL DEFAULT 'pending',
    fail_reason TEXT NOT NULL DEFAULT '',
    page_title TEXT NOT NULL DEFAULT '',
    homepage_excerpt TEXT NOT NULL DEFAULT '',
    tech_stack_json TEXT NOT NULL DEFAULT '[]',
    mx_provider TEXT NOT NULL DEFAULT '',
    careers_url TEXT NOT NULL DEFAULT '',
    has_open_jobs INTEGER NOT NULL DEFAULT 0,
    jobs_snippet TEXT NOT NULL DEFAULT '',
    icp_status TEXT NOT NULL DEFAULT 'pending',
    icp_score INTEGER,
    icp_reason TEXT NOT NULL DEFAULT '',
    business_summary TEXT NOT NULL DEFAULT '',
    sample_selected INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, domain)
);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    company_id INTEGER REFERENCES batch_companies(id) ON DELETE SET NULL,
    raw_first_name TEXT NOT NULL DEFAULT '',
    raw_last_name TEXT NOT NULL DEFAULT '',
    raw_title TEXT NOT NULL DEFAULT '',
    raw_company TEXT NOT NULL DEFAULT '',
    clean_first_name TEXT NOT NULL DEFAULT '',
    clean_last_name TEXT NOT NULL DEFAULT '',
    clean_full_name TEXT NOT NULL DEFAULT '',
    clean_title TEXT NOT NULL DEFAULT '',
    clean_company TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    linkedin_url TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    employees TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    seniority_rank INTEGER NOT NULL DEFAULT 50,
    dedup_status TEXT NOT NULL DEFAULT 'active',
    email_status TEXT NOT NULL DEFAULT 'pending',
    buying_signal TEXT NOT NULL DEFAULT '',
    signal_source TEXT NOT NULL DEFAULT '',
    signal_category TEXT NOT NULL DEFAULT '',
    signal_manual INTEGER NOT NULL DEFAULT 0,
    delivery_status TEXT NOT NULL DEFAULT 'candidate',
    delivered_at TEXT,
    replaces_lead_id INTEGER,
    replaced_by_lead_id INTEGER,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    step TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0,
    succeeded INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    log_lines_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS replacement_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    bounced_lead_id INTEGER,
    bounced_email TEXT NOT NULL,
    replacement_lead_id INTEGER,
    replacement_email TEXT NOT NULL DEFAULT '',
    synced_to_sheets INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bc_batch_status ON batch_companies(batch_id, domain_status, icp_status);
CREATE INDEX IF NOT EXISTS idx_leads_batch_status ON leads(batch_id, dedup_status, email_status, delivery_status);
CREATE INDEX IF NOT EXISTS idx_leads_batch_domain ON leads(batch_id, domain);
CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email);
CREATE INDEX IF NOT EXISTS idx_jobs_batch ON jobs(batch_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_replacements_batch ON replacement_events(batch_id, id DESC);
"""


def init_db(db_path: Path | str | None = None) -> None:
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        # Ensure dry_run default exists in app_settings if never set
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'dry_run'"
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('dry_run', ?)",
                ("true" if settings.dry_run else "false",),
            )


def get_effective_dry_run(db_path: Path | str | None = None) -> bool:
    try:
        with db_session(db_path) as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'dry_run'"
            ).fetchone()
            if row is not None:
                return row["value"].lower() in ("1", "true", "yes", "on")
    except sqlite3.OperationalError:
        pass
    return bool(settings.dry_run)


def set_effective_dry_run(enabled: bool, db_path: Path | str | None = None) -> bool:
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES ('dry_run', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            ("true" if enabled else "false",),
        )
    return enabled


def get_cache_stats(conn: sqlite3.Connection) -> dict[str, int]:
    d_row = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN is_alive = 1 THEN 1 ELSE 0 END) AS alive FROM domains_cache"
    ).fetchone()
    e_row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN final_status IN ('verified', 'catch_all_safe') THEN 1 ELSE 0 END) AS deliverable,
            SUM(CASE WHEN hard_bounced = 1 THEN 1 ELSE 0 END) AS hard_bounced
        FROM email_cache
        """
    ).fetchone()
    return {
        "domains_cached": int(d_row["total"] or 0),
        "domains_alive": int(d_row["alive"] or 0),
        "emails_cached": int(e_row["total"] or 0),
        "emails_deliverable": int(e_row["deliverable"] or 0),
        "emails_hard_bounced": int(e_row["hard_bounced"] or 0),
    }


def _count_credit_candidates(conn: sqlite3.Connection, batch_id: int) -> dict[str, int]:
    batch = conn.execute(
        "SELECT max_per_domain, verify_buffer, use_bounceban FROM batches WHERE id = ?",
        (batch_id,),
    ).fetchone()
    if batch is None:
        return {"icp_calls": 0, "mv_calls": 0, "bb_calls": 0}

    buffer_limit = int(batch["max_per_domain"]) + int(batch["verify_buffer"])

    icp_pending = conn.execute(
        """
        SELECT COUNT(*) FROM batch_companies
        WHERE batch_id = ? AND domain_status = 'alive' AND icp_status = 'pending'
        """,
        (batch_id,),
    ).fetchone()[0]

    # Leads in approved companies within buffer limit that are still pending verification
    rows = conn.execute(
        """
        SELECT l.domain, l.email, l.email_status, ec.final_status AS cached_status, ec.hard_bounced AS cached_bounce
        FROM leads l
        JOIN batch_companies c ON c.id = l.company_id
        LEFT JOIN email_cache ec ON ec.email = l.email
        WHERE l.batch_id = ?
          AND l.dedup_status = 'active'
          AND l.email != ''
          AND c.icp_status IN ('approved', 'manual_approved')
        ORDER BY l.domain ASC, l.seniority_rank ASC, l.id ASC
        """,
        (batch_id,),
    ).fetchall()

    domain_counts: dict[str, int] = {}
    mv_needed = 0
    bb_needed = 0
    for r in rows:
        d = r["domain"] or "__nodomain__"
        cnt = domain_counts.get(d, 0)
        if cnt >= buffer_limit:
            continue
        domain_counts[d] = cnt + 1
        if r["email_status"] == "pending" and not r["cached_status"] and not r["cached_bounce"]:
            mv_needed += 1
        if (
            int(batch["use_bounceban"]) == 1
            and r["email_status"] == "catch_all_unverified"
        ):
            bb_needed += 1

    return {
        "icp_calls": int(icp_pending),
        "mv_calls": int(mv_needed),
        "bb_calls": int(bb_needed),
    }


def get_batch_stats(conn: sqlite3.Connection, batch_id: int) -> dict[str, Any]:
    lead_agg = conn.execute(
        """
        SELECT
            COUNT(*) AS raw_rows,
            SUM(CASE WHEN dedup_status = 'active' THEN 1 ELSE 0 END) AS active_leads,
            SUM(CASE WHEN dedup_status != 'active' THEN 1 ELSE 0 END) AS duplicates,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'pending' THEN 1 ELSE 0 END) AS emails_pending,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'verified' THEN 1 ELSE 0 END) AS emails_verified,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'catch_all_safe' THEN 1 ELSE 0 END) AS emails_catch_all_safe,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'catch_all_unverified' THEN 1 ELSE 0 END) AS emails_catch_all_unverified,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'invalid' THEN 1 ELSE 0 END) AS emails_invalid,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'risky' THEN 1 ELSE 0 END) AS emails_risky,
            SUM(CASE WHEN dedup_status = 'active' AND email_status = 'hard_bounced' THEN 1 ELSE 0 END) AS emails_hard_bounced,
            SUM(CASE WHEN delivery_status = 'delivered' THEN 1 ELSE 0 END) AS delivered,
            SUM(CASE WHEN delivery_status = 'reserve' THEN 1 ELSE 0 END) AS reserve,
            SUM(CASE WHEN delivery_status = 'bounced' THEN 1 ELSE 0 END) AS bounced,
            SUM(CASE WHEN delivery_status LIKE 'excluded_%' THEN 1 ELSE 0 END) AS excluded
        FROM leads
        WHERE batch_id = ?
        """,
        (batch_id,),
    ).fetchone()

    comp_agg = conn.execute(
        """
        SELECT
            COUNT(*) AS unique_domains,
            SUM(CASE WHEN domain_status = 'pending' THEN 1 ELSE 0 END) AS domains_pending,
            SUM(CASE WHEN domain_status = 'alive' THEN 1 ELSE 0 END) AS domains_alive,
            SUM(CASE WHEN domain_status IN ('dead', 'parked') THEN 1 ELSE 0 END) AS domains_dead,
            SUM(CASE WHEN domain_status = 'parked' THEN 1 ELSE 0 END) AS domains_parked,
            SUM(CASE WHEN domain_status = 'alive' AND icp_status IN ('approved', 'manual_approved') THEN 1 ELSE 0 END) AS icp_approved,
            SUM(CASE WHEN domain_status = 'alive' AND icp_status IN ('rejected', 'manual_rejected') THEN 1 ELSE 0 END) AS icp_rejected,
            SUM(CASE WHEN domain_status = 'alive' AND icp_status = 'pending' THEN 1 ELSE 0 END) AS icp_pending,
            SUM(CASE WHEN sample_selected = 1 THEN 1 ELSE 0 END) AS sample_count
        FROM batch_companies
        WHERE batch_id = ?
        """,
        (batch_id,),
    ).fetchone()

    repl_count = conn.execute(
        "SELECT COUNT(*) FROM replacement_events WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()[0]

    estimated_credits = _count_credit_candidates(conn, batch_id)

    return {
        "raw_rows": int(lead_agg["raw_rows"] or 0),
        "active_leads": int(lead_agg["active_leads"] or 0),
        "duplicates": int(lead_agg["duplicates"] or 0),
        "unique_domains": int(comp_agg["unique_domains"] or 0),
        "domains_pending": int(comp_agg["domains_pending"] or 0),
        "domains_alive": int(comp_agg["domains_alive"] or 0),
        "domains_dead": int(comp_agg["domains_dead"] or 0),
        "domains_parked": int(comp_agg["domains_parked"] or 0),
        "icp_approved": int(comp_agg["icp_approved"] or 0),
        "icp_rejected": int(comp_agg["icp_rejected"] or 0),
        "icp_pending": int(comp_agg["icp_pending"] or 0),
        "sample_count": int(comp_agg["sample_count"] or 0),
        "emails_pending": int(lead_agg["emails_pending"] or 0),
        "emails_verified": int(lead_agg["emails_verified"] or 0),
        "emails_catch_all_safe": int(lead_agg["emails_catch_all_safe"] or 0),
        "emails_catch_all_unverified": int(lead_agg["emails_catch_all_unverified"] or 0),
        "emails_invalid": int(lead_agg["emails_invalid"] or 0),
        "emails_risky": int(lead_agg["emails_risky"] or 0),
        "emails_hard_bounced": int(lead_agg["emails_hard_bounced"] or 0),
        "delivered": int(lead_agg["delivered"] or 0),
        "reserve": int(lead_agg["reserve"] or 0),
        "bounced": int(lead_agg["bounced"] or 0),
        "excluded": int(lead_agg["excluded"] or 0),
        "replacements_done": int(repl_count or 0),
        "estimated_credits": estimated_credits,
    }


def serialize_batch(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    data = dict(row)
    try:
        data["target_titles"] = json.loads(data.get("target_titles_json") or "[]")
    except json.JSONDecodeError:
        data["target_titles"] = []
    try:
        data["field_mapping"] = json.loads(data.get("field_mapping_json") or "{}")
    except json.JSONDecodeError:
        data["field_mapping"] = {}
    data["use_bounceban"] = bool(data.get("use_bounceban"))
    if conn is not None:
        data["stats"] = get_batch_stats(conn, int(data["id"]))
        client_row = None
        if data.get("client_id"):
            client_row = conn.execute(
                "SELECT name FROM clients WHERE id = ?", (data["client_id"],)
            ).fetchone()
        data["client_name"] = client_row["name"] if client_row else ""
    return data


def serialize_company(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["tech_stack"] = json.loads(data.get("tech_stack_json") or "[]")
    except json.JSONDecodeError:
        data["tech_stack"] = []
    data["has_open_jobs"] = bool(data.get("has_open_jobs"))
    data["sample_selected"] = bool(data.get("sample_selected"))
    return data


def serialize_lead(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["extra"] = json.loads(data.get("extra_json") or "{}")
    except json.JSONDecodeError:
        data["extra"] = {}
    data["signal_manual"] = bool(data.get("signal_manual"))
    return data


def serialize_job(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["log_lines"] = json.loads(data.get("log_lines_json") or "[]")
    except json.JSONDecodeError:
        data["log_lines"] = []
    return data
