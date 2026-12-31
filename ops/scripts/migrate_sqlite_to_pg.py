#!/usr/bin/env python3
"""One-time migration script: copy legacy SQLite datazo_ops.db into PostgreSQL 16."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

# Ensure `app` package is importable when run from repo root or scripts/
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import settings  # noqa: E402
from app.db import backfill_client_delivered_history, db_session, init_db, jsonb  # noqa: E402


def _parse_json(val: Any, fallback: Any) -> Any:
    if val is None or val == "":
        return fallback
    if isinstance(val, (dict, list)):
        return val
    try:
        return json.loads(val)
    except (TypeError, json.JSONDecodeError):
        return fallback


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def _table_exists(sq: sqlite3.Connection, table_name: str) -> bool:
    row = sq.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    return row is not None


def _reset_seq(conn, table: str) -> None:
    conn.execute(
        f"""
        SELECT setval(
            pg_get_serial_sequence('{table}', 'id'),
            COALESCE((SELECT MAX(id) FROM {table}), 1),
            EXISTS (SELECT 1 FROM {table})
        )
        """
    )


def migrate(sqlite_path: Path, database_url: str) -> None:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite file not found: {sqlite_path}")

    print(f"[migrate] Initializing PostgreSQL schema at {database_url} ...")
    init_db(database_url)

    sq = sqlite3.connect(str(sqlite_path))
    sq.row_factory = sqlite3.Row

    try:
        with db_session(database_url) as pg:
            # 1. app_settings
            if _table_exists(sq, "app_settings"):
                rows = sq.execute("SELECT key, value FROM app_settings").fetchall()
                for r in rows:
                    pg.execute(
                        """
                        INSERT INTO app_settings (key, value) VALUES (%s, %s)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        (r["key"], r["value"]),
                    )
                print(f"[migrate] app_settings: {len(rows)} row(s)")

            # 2. clients
            if _table_exists(sq, "clients"):
                rows = sq.execute("SELECT * FROM clients ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO clients (
                            id, name, default_icp_prompt, default_negative_icp, default_target_titles,
                            default_max_per_domain, default_use_bounceban, default_sheet_url,
                            default_webhook_url, default_field_mapping_json,
                            dedup_company_mode, company_cooldown_days, signal_keywords, signal_language,
                            created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d["name"],
                            d.get("default_icp_prompt") or "",
                            d.get("default_negative_icp") or "",
                            d.get("default_target_titles") or "",
                            int(d.get("default_max_per_domain") or 2),
                            _to_bool(d.get("default_use_bounceban")),
                            d.get("default_sheet_url") or "",
                            d.get("default_webhook_url") or "",
                            jsonb(_parse_json(d.get("default_field_mapping_json"), {})),
                            d.get("dedup_company_mode") or "exclude_company",
                            int(d.get("company_cooldown_days") or 0),
                            d.get("signal_keywords") or "",
                            d.get("signal_language") or "en",
                            d["created_at"],
                        ),
                    )
                _reset_seq(pg, "clients")
                print(f"[migrate] clients: {len(rows)} row(s)")

            # 3. batches
            if _table_exists(sq, "batches"):
                rows = sq.execute("SELECT * FROM batches ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO batches (
                            id, client_id, name, target_count, icp_prompt, negative_icp,
                            target_titles_json, max_per_domain, verify_buffer, use_bounceban,
                            signal_language, sheet_url, webhook_url, field_mapping_json,
                            status, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d.get("client_id"),
                            d["name"],
                            int(d.get("target_count") or 500),
                            d.get("icp_prompt") or "",
                            d.get("negative_icp") or "",
                            jsonb(_parse_json(d.get("target_titles_json"), [])),
                            int(d.get("max_per_domain") or 2),
                            int(d.get("verify_buffer") if d.get("verify_buffer") is not None else 2),
                            _to_bool(d.get("use_bounceban")),
                            d.get("signal_language") or "en",
                            d.get("sheet_url") or "",
                            d.get("webhook_url") or "",
                            jsonb(_parse_json(d.get("field_mapping_json"), {})),
                            d.get("status") or "created",
                            d["created_at"],
                            d["updated_at"],
                        ),
                    )
                _reset_seq(pg, "batches")
                print(f"[migrate] batches: {len(rows)} row(s)")

            # 4. domains_cache
            if _table_exists(sq, "domains_cache"):
                rows = sq.execute("SELECT * FROM domains_cache").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO domains_cache (
                            domain, final_url, http_status, is_alive, is_parked, is_waf_protected,
                            fail_reason, page_title, homepage_text, tech_stack_json, mx_provider,
                            careers_url, has_open_jobs, jobs_snippet, checked_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (domain) DO NOTHING
                        """,
                        (
                            d["domain"],
                            d.get("final_url") or "",
                            d.get("http_status"),
                            _to_bool(d.get("is_alive")),
                            _to_bool(d.get("is_parked")),
                            _to_bool(d.get("is_waf_protected")),
                            d.get("fail_reason") or "",
                            d.get("page_title") or "",
                            d.get("homepage_text") or "",
                            jsonb(_parse_json(d.get("tech_stack_json"), [])),
                            d.get("mx_provider") or "",
                            d.get("careers_url") or "",
                            _to_bool(d.get("has_open_jobs")),
                            d.get("jobs_snippet") or "",
                            d["checked_at"],
                        ),
                    )
                print(f"[migrate] domains_cache: {len(rows)} row(s)")

            # 5. email_cache
            if _table_exists(sq, "email_cache"):
                rows = sq.execute("SELECT * FROM email_cache").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO email_cache (
                            email, mv_status, mv_raw_json, bb_status, bb_raw_json,
                            final_status, hard_bounced, verified_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (email) DO NOTHING
                        """,
                        (
                            d["email"],
                            d.get("mv_status") or "",
                            jsonb(_parse_json(d.get("mv_raw_json"), {})),
                            d.get("bb_status") or "",
                            jsonb(_parse_json(d.get("bb_raw_json"), {})),
                            d.get("final_status") or "",
                            _to_bool(d.get("hard_bounced")),
                            d["verified_at"],
                        ),
                    )
                print(f"[migrate] email_cache: {len(rows)} row(s)")

            # 6. batch_companies
            if _table_exists(sq, "batch_companies"):
                rows = sq.execute("SELECT * FROM batch_companies ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO batch_companies (
                            id, batch_id, domain, raw_company_name, clean_company_name,
                            industry, employees, location, domain_status, fail_reason,
                            page_title, homepage_excerpt, tech_stack_json, mx_provider,
                            careers_url, has_open_jobs, jobs_snippet,
                            website_hook, open_jobs_json, open_jobs_count,
                            ads_active_count, ads_summary, ads_url, ads_details_json,
                            signals_fetched_at, icp_status, icp_score, icp_reason,
                            business_summary, sample_selected, updated_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d["batch_id"],
                            d["domain"],
                            d.get("raw_company_name") or "",
                            d.get("clean_company_name") or "",
                            d.get("industry") or "",
                            d.get("employees") or "",
                            d.get("location") or "",
                            d.get("domain_status") or "pending",
                            d.get("fail_reason") or "",
                            d.get("page_title") or "",
                            d.get("homepage_excerpt") or "",
                            jsonb(_parse_json(d.get("tech_stack_json"), [])),
                            d.get("mx_provider") or "",
                            d.get("careers_url") or "",
                            _to_bool(d.get("has_open_jobs")),
                            d.get("jobs_snippet") or "",
                            d.get("website_hook") or "",
                            jsonb(_parse_json(d.get("open_jobs_json"), [])),
                            int(d.get("open_jobs_count") or 0),
                            int(d.get("ads_active_count") or 0),
                            d.get("ads_summary") or "",
                            d.get("ads_url") or "",
                            jsonb(_parse_json(d.get("ads_details_json"), {})),
                            d.get("signals_fetched_at") or None,
                            d.get("icp_status") or "pending",
                            d.get("icp_score"),
                            d.get("icp_reason") or "",
                            d.get("business_summary") or "",
                            _to_bool(d.get("sample_selected")),
                            d["updated_at"],
                        ),
                    )
                _reset_seq(pg, "batch_companies")
                print(f"[migrate] batch_companies: {len(rows)} row(s)")

            # 7. leads
            if _table_exists(sq, "leads"):
                rows = sq.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO leads (
                            id, batch_id, company_id,
                            raw_first_name, raw_last_name, raw_title, raw_company,
                            clean_first_name, clean_last_name, clean_full_name, clean_title, clean_company,
                            email, domain, linkedin_url,
                            city, state, country, employees, industry,
                            seniority_rank, dedup_status, email_status,
                            buying_signal, signal_source, signal_category, signal_url, signal_manual,
                            delivery_status, delivered_at, replaces_lead_id, replaced_by_lead_id,
                            extra_json, created_at, updated_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d["batch_id"],
                            d.get("company_id"),
                            d.get("raw_first_name") or "",
                            d.get("raw_last_name") or "",
                            d.get("raw_title") or "",
                            d.get("raw_company") or "",
                            d.get("clean_first_name") or "",
                            d.get("clean_last_name") or "",
                            d.get("clean_full_name") or "",
                            d.get("clean_title") or "",
                            d.get("clean_company") or "",
                            d.get("email") or "",
                            d.get("domain") or "",
                            d.get("linkedin_url") or "",
                            d.get("city") or "",
                            d.get("state") or "",
                            d.get("country") or "",
                            d.get("employees") or "",
                            d.get("industry") or "",
                            int(d.get("seniority_rank") if d.get("seniority_rank") is not None else 50),
                            d.get("dedup_status") or "active",
                            d.get("email_status") or "pending",
                            d.get("buying_signal") or "",
                            d.get("signal_source") or "",
                            d.get("signal_category") or "",
                            d.get("signal_url") or "",
                            _to_bool(d.get("signal_manual")),
                            d.get("delivery_status") or "candidate",
                            d.get("delivered_at") or None,
                            d.get("replaces_lead_id"),
                            d.get("replaced_by_lead_id"),
                            jsonb(_parse_json(d.get("extra_json"), {})),
                            d["created_at"],
                            d["updated_at"],
                        ),
                    )
                _reset_seq(pg, "leads")
                print(f"[migrate] leads: {len(rows)} row(s)")

            # 8. jobs
            if _table_exists(sq, "jobs"):
                rows = sq.execute("SELECT * FROM jobs ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO jobs (
                            id, batch_id, step, status, total, processed, succeeded,
                            failed_count, log_lines_json, error_message, started_at, finished_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d["batch_id"],
                            d["step"],
                            d["status"],
                            int(d.get("total") or 0),
                            int(d.get("processed") or 0),
                            int(d.get("succeeded") or 0),
                            int(d.get("failed_count") or 0),
                            jsonb(_parse_json(d.get("log_lines_json"), [])),
                            d.get("error_message") or "",
                            d["started_at"],
                            d.get("finished_at") or None,
                        ),
                    )
                _reset_seq(pg, "jobs")
                print(f"[migrate] jobs: {len(rows)} row(s)")

            # 9. replacement_events
            if _table_exists(sq, "replacement_events"):
                rows = sq.execute("SELECT * FROM replacement_events ORDER BY id ASC").fetchall()
                for r in rows:
                    d = dict(r)
                    pg.execute(
                        """
                        INSERT INTO replacement_events (
                            id, batch_id, bounced_lead_id, bounced_email,
                            replacement_lead_id, replacement_email, synced_to_sheets, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            d["id"],
                            d["batch_id"],
                            d.get("bounced_lead_id"),
                            d["bounced_email"],
                            d.get("replacement_lead_id"),
                            d.get("replacement_email") or "",
                            _to_bool(d.get("synced_to_sheets")),
                            d["created_at"],
                        ),
                    )
                _reset_seq(pg, "replacement_events")
                print(f"[migrate] replacement_events: {len(rows)} row(s)")

            backfilled = backfill_client_delivered_history(pg)
            print(f"[migrate] backfilled client_delivered_history: {backfilled} row(s)")

        print("[migrate] Done.")
    finally:
        sq.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate Datazo Ops SQLite DB to PostgreSQL 16.")
    parser.add_argument(
        "--sqlite",
        default=str(ROOT_DIR / "data" / "datazo_ops.db"),
        help="Path to legacy SQLite database file (default: ops/data/datazo_ops.db)",
    )
    parser.add_argument(
        "--database-url",
        default=settings.database_url,
        help="Target PostgreSQL DATABASE_URL (default: from settings/.env)",
    )
    args = parser.parse_args()
    migrate(Path(args.sqlite), args.database_url)


if __name__ == "__main__":
    main()
