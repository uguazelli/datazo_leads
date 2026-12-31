from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from app.db import ensure_json, jsonb, to_iso, utc_now
from app.pipeline.hygiene import (
    clean_company_name,
    clean_person_name,
    normalize_domain,
    normalize_email,
    normalize_linkedin,
)

VALID_DEDUP_MODES = ("exclude_company", "cumulative_cap", "person_only")
VALID_SIGNAL_LANGUAGES = ("en", "pt-br")

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_DOMAIN_LIKE_RE = re.compile(r"^(?:https?://)?(?:www\.)?([a-z0-9\-]+\.)+[a-z]{2,}(?:/.*)?$", re.I)


def _as_utc(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        try:
            dt = datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _fmt_date(val: Any) -> str:
    dt = _as_utc(val)
    if dt is not None:
        return dt.strftime("%Y-%m-%d")
    raw = to_iso(val) or ""
    return raw[:10] if len(raw) >= 10 else raw


def _format_reason(entry_type: str, batch_name: str, delivered_at: Any, label: str = "") -> str:
    date_part = _fmt_date(delivered_at)
    date_suffix = f" ({date_part})" if date_part else ""
    if entry_type == "manual_suppression":
        src = batch_name or "Manual suppression"
        return f"{src}{date_suffix}" if not label else f"{label} — {src}{date_suffix}"
    batch_label = batch_name or "previous batch"
    prefix = label or "Already delivered"
    return f"{prefix} in '{batch_label}'{date_suffix}"


@dataclass
class ClientMemorySnapshot:
    client_id: int
    dedup_company_mode: str = "exclude_company"
    company_cooldown_days: int = 0
    delivered_emails: dict[str, str] = field(default_factory=dict)
    delivered_linkedins: dict[str, str] = field(default_factory=dict)
    delivered_people: dict[tuple[str, str], str] = field(default_factory=dict)
    delivered_domains_count: dict[str, int] = field(default_factory=dict)
    delivered_domains_reason: dict[str, str] = field(default_factory=dict)
    suppressed_domains: dict[str, str] = field(default_factory=dict)

    def check_person(
        self,
        email: str,
        linkedin_url: str,
        domain: str,
        clean_full_name: str,
    ) -> str | None:
        em = (email or "").strip().lower()
        if em and em in self.delivered_emails:
            return self.delivered_emails[em]
        li = (linkedin_url or "").strip().rstrip("/")
        if li and li in self.delivered_linkedins:
            return self.delivered_linkedins[li]
        dom = (domain or "").strip().lower()
        name_low = (clean_full_name or "").strip().lower()
        if dom and name_low and (dom, name_low) in self.delivered_people:
            return self.delivered_people[(dom, name_low)]
        return None

    def check_company(self, domain: str, max_per_domain: int) -> tuple[bool, int, str]:
        """Returns (is_blocked, remaining_slots, reason)."""
        dom = (domain or "").strip().lower()
        if not dom:
            return False, max_per_domain, ""

        # Explicit domain-level suppression always blocks regardless of mode
        if dom in self.suppressed_domains:
            return True, 0, self.suppressed_domains[dom]

        prior_count = self.delivered_domains_count.get(dom, 0)
        reason = self.delivered_domains_reason.get(dom, "")

        if self.dedup_company_mode == "person_only":
            return False, max_per_domain, ""

        if self.dedup_company_mode == "cumulative_cap":
            remaining = max(0, int(max_per_domain) - prior_count)
            if remaining == 0:
                cap_reason = reason or f"Cumulative cap reached ({prior_count}/{max_per_domain} delivered)"
                if reason and "cap" not in reason.lower():
                    cap_reason = f"Company cap reached ({prior_count}/{max_per_domain}): {reason}"
                return True, 0, cap_reason
            return False, remaining, reason

        # Default: exclude_company
        if prior_count > 0:
            return True, 0, reason or "Company already delivered to this client"
        return False, max_per_domain, ""


def load_client_memory(
    conn: psycopg.Connection,
    client_id: int,
    exclude_batch_id: int | None = None,
) -> ClientMemorySnapshot:
    c_row = conn.execute(
        "SELECT dedup_company_mode, company_cooldown_days FROM clients WHERE id = %s",
        (client_id,),
    ).fetchone()
    if c_row is None:
        return ClientMemorySnapshot(client_id=client_id)

    mode = str(c_row["dedup_company_mode"] or "exclude_company")
    if mode not in VALID_DEDUP_MODES:
        mode = "exclude_company"
    cooldown_days = max(0, int(c_row["company_cooldown_days"] or 0))
    cutoff = utc_now() - timedelta(days=cooldown_days) if cooldown_days > 0 else None

    snap = ClientMemorySnapshot(
        client_id=client_id,
        dedup_company_mode=mode,
        company_cooldown_days=cooldown_days,
    )

    seen_lead_ids: set[int] = set()

    def _register(
        email: str,
        linkedin: str,
        domain: str,
        full_name_lower: str,
        entry_type: str,
        batch_name: str,
        delivered_at: Any,
        source_lead_id: int | None = None,
    ) -> None:
        if source_lead_id is not None:
            if source_lead_id in seen_lead_ids:
                return
            seen_lead_ids.add(source_lead_id)

        em = (email or "").strip().lower()
        li = (linkedin or "").strip().rstrip("/")
        dom = (domain or "").strip().lower()
        fn = (full_name_lower or "").strip().lower()

        is_person_row = bool(em or li or fn)
        dt = _as_utc(delivered_at)
        within_cooldown = cutoff is None or dt is None or dt >= cutoff

        person_reason = _format_reason(entry_type, batch_name, delivered_at, "Already delivered")
        if em and em not in snap.delivered_emails:
            snap.delivered_emails[em] = person_reason
        if li and li not in snap.delivered_linkedins:
            snap.delivered_linkedins[li] = person_reason
        if dom and fn and (dom, fn) not in snap.delivered_people:
            snap.delivered_people[(dom, fn)] = person_reason

        if dom and within_cooldown:
            if entry_type == "manual_suppression" and not is_person_row:
                snap.suppressed_domains[dom] = _format_reason(
                    entry_type, batch_name, delivered_at, "Company suppressed"
                )
            else:
                snap.delivered_domains_count[dom] = snap.delivered_domains_count.get(dom, 0) + 1
                if dom not in snap.delivered_domains_reason:
                    snap.delivered_domains_reason[dom] = _format_reason(
                        entry_type, batch_name, delivered_at, "Company delivered"
                    )

    # 1. Durable history table (survives batch deletion + includes manual suppressions)
    if exclude_batch_id is not None:
        hist_rows = conn.execute(
            """
            SELECT email, linkedin_url, domain, clean_full_name_lower,
                   source_batch_name, source_lead_id, entry_type, delivered_at
            FROM client_delivered_history
            WHERE client_id = %s
              AND (source_batch_id IS NULL OR source_batch_id != %s)
            ORDER BY delivered_at DESC, id DESC
            """,
            (client_id, exclude_batch_id),
        ).fetchall()
    else:
        hist_rows = conn.execute(
            """
            SELECT email, linkedin_url, domain, clean_full_name_lower,
                   source_batch_name, source_lead_id, entry_type, delivered_at
            FROM client_delivered_history
            WHERE client_id = %s
            ORDER BY delivered_at DESC, id DESC
            """,
            (client_id,),
        ).fetchall()

    for r in hist_rows:
        _register(
            email=r["email"],
            linkedin=r["linkedin_url"],
            domain=r["domain"],
            full_name_lower=r["clean_full_name_lower"],
            entry_type=r["entry_type"],
            batch_name=r["source_batch_name"],
            delivered_at=r["delivered_at"],
            source_lead_id=int(r["source_lead_id"]) if r["source_lead_id"] is not None else None,
        )

    # 2. Live cross-batch safety union (in case another batch was updated without history row)
    # Never includes 'reserve' leads!
    if exclude_batch_id is not None:
        live_rows = conn.execute(
            """
            SELECT l.id, l.email, l.linkedin_url, l.domain,
                   LOWER(l.clean_full_name) AS clean_full_name_lower,
                   b.name AS batch_name,
                   COALESCE(l.delivered_at, l.updated_at) AS delivered_at
            FROM leads l
            JOIN batches b ON b.id = l.batch_id
            WHERE b.client_id = %s
              AND l.batch_id != %s
              AND l.delivery_status IN ('delivered', 'bounced')
            ORDER BY COALESCE(l.delivered_at, l.updated_at) DESC, l.id DESC
            """,
            (client_id, exclude_batch_id),
        ).fetchall()
    else:
        live_rows = conn.execute(
            """
            SELECT l.id, l.email, l.linkedin_url, l.domain,
                   LOWER(l.clean_full_name) AS clean_full_name_lower,
                   b.name AS batch_name,
                   COALESCE(l.delivered_at, l.updated_at) AS delivered_at
            FROM leads l
            JOIN batches b ON b.id = l.batch_id
            WHERE b.client_id = %s
              AND l.delivery_status IN ('delivered', 'bounced')
            ORDER BY COALESCE(l.delivered_at, l.updated_at) DESC, l.id DESC
            """,
            (client_id,),
        ).fetchall()

    for r in live_rows:
        _register(
            email=r["email"],
            linkedin=r["linkedin_url"],
            domain=r["domain"],
            full_name_lower=r["clean_full_name_lower"],
            entry_type="delivery",
            batch_name=r["batch_name"],
            delivered_at=r["delivered_at"],
            source_lead_id=int(r["id"]),
        )

    return snap


def record_delivered_leads(
    conn: psycopg.Connection,
    batch_id: int,
    lead_ids: list[int] | None = None,
) -> int:
    """Persist delivered/bounced leads of a client-linked batch into client_delivered_history."""
    batch = conn.execute(
        "SELECT id, client_id, name FROM batches WHERE id = %s",
        (batch_id,),
    ).fetchone()
    if batch is None or batch["client_id"] is None:
        return 0

    client_id = int(batch["client_id"])
    batch_name = str(batch["name"] or "")

    if lead_ids is not None:
        ids = [int(i) for i in lead_ids if i is not None]
        if not ids:
            return 0
        cur = conn.execute(
            """
            INSERT INTO client_delivered_history (
                client_id, email, linkedin_url, domain, clean_full_name_lower,
                clean_company, source_batch_id, source_batch_name, source_lead_id,
                entry_type, delivered_at, created_at
            )
            SELECT
                %s,
                COALESCE(l.email, ''),
                COALESCE(l.linkedin_url, ''),
                COALESCE(l.domain, ''),
                LOWER(COALESCE(l.clean_full_name, '')),
                COALESCE(l.clean_company, ''),
                %s,
                %s,
                l.id,
                'delivery',
                COALESCE(l.delivered_at, l.updated_at, NOW()),
                NOW()
            FROM leads l
            WHERE l.batch_id = %s
              AND l.id = ANY(%s)
              AND l.delivery_status IN ('delivered', 'bounced')
            ON CONFLICT (client_id, source_lead_id) WHERE source_lead_id IS NOT NULL DO NOTHING
            """,
            (client_id, batch_id, batch_name, batch_id, ids),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO client_delivered_history (
                client_id, email, linkedin_url, domain, clean_full_name_lower,
                clean_company, source_batch_id, source_batch_name, source_lead_id,
                entry_type, delivered_at, created_at
            )
            SELECT
                %s,
                COALESCE(l.email, ''),
                COALESCE(l.linkedin_url, ''),
                COALESCE(l.domain, ''),
                LOWER(COALESCE(l.clean_full_name, '')),
                COALESCE(l.clean_company, ''),
                %s,
                %s,
                l.id,
                'delivery',
                COALESCE(l.delivered_at, l.updated_at, NOW()),
                NOW()
            FROM leads l
            WHERE l.batch_id = %s
              AND l.delivery_status IN ('delivered', 'bounced')
            ON CONFLICT (client_id, source_lead_id) WHERE source_lead_id IS NOT NULL DO NOTHING
            """,
            (client_id, batch_id, batch_name, batch_id),
        )
    return int(cur.rowcount or 0)


def import_client_suppressions(
    conn: psycopg.Connection,
    client_id: int,
    raw_text: str,
    source_label: str = "Manual suppression",
) -> dict[str, int]:
    """Import previously delivered emails, domains, or CSV exports into client_delivered_history."""
    client_row = conn.execute("SELECT id FROM clients WHERE id = %s", (client_id,)).fetchone()
    if client_row is None:
        raise ValueError("Client not found.")

    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Suppression input is empty.")

    # Preload existing keys for fast deduplication
    existing_emails: set[str] = set()
    existing_linkedins: set[str] = set()
    existing_domain_only: set[str] = set()
    for r in conn.execute(
        """
        SELECT email, linkedin_url, domain, clean_full_name_lower
        FROM client_delivered_history
        WHERE client_id = %s
        """,
        (client_id,),
    ).fetchall():
        if r["email"]:
            existing_emails.add(r["email"].lower())
        if r["linkedin_url"]:
            existing_linkedins.add(r["linkedin_url"].rstrip("/"))
        if r["domain"] and not r["email"] and not r["linkedin_url"] and not r["clean_full_name_lower"]:
            existing_domain_only.add(r["domain"].lower())

    rows_read = 0
    emails_added = 0
    domains_added = 0
    skipped_existing = 0
    now = utc_now()
    label = (source_label or "Manual suppression").strip()[:120]

    # Detect CSV mode if first non-empty line has a comma/semicolon and header-like keywords
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    header_low = first_line.lower()
    is_csv = ("," in first_line or ";" in first_line) and any(
        kw in header_low
        for kw in ("email", "e-mail", "domain", "website", "site", "linkedin", "company", "empresa")
    )

    if is_csv:
        delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        headers = {h.strip().lower(): h for h in (reader.fieldnames or []) if h}

        def _pick(row: dict[str, Any], *aliases: str) -> str:
            for a in aliases:
                if a in headers:
                    return str(row.get(headers[a]) or "").strip()
            return ""

        for raw_row in reader:
            if not any(str(v or "").strip() for v in raw_row.values()):
                continue
            rows_read += 1
            email = normalize_email(_pick(raw_row, "email", "e-mail", "work email", "email address"))
            website = _pick(raw_row, "domain", "company domain", "website", "company website", "site", "url")
            domain = normalize_domain(website, email)
            linkedin = normalize_linkedin(_pick(raw_row, "linkedin", "linkedin url", "person linkedin url"))
            first = _pick(raw_row, "first name", "firstname", "nome")
            last = _pick(raw_row, "last name", "lastname", "sobrenome")
            full = _pick(raw_row, "contact name", "full name", "name", "nome completo")
            _, _, clean_full = clean_person_name(first, last, full)
            company = clean_company_name(_pick(raw_row, "company", "company name", "empresa", "organization"))

            if not email and not domain and not linkedin:
                continue

            if email and email in existing_emails:
                skipped_existing += 1
                continue
            if linkedin and linkedin in existing_linkedins and not email:
                skipped_existing += 1
                continue
            if not email and not linkedin and not clean_full and domain and domain in existing_domain_only:
                skipped_existing += 1
                continue

            conn.execute(
                """
                INSERT INTO client_delivered_history (
                    client_id, email, linkedin_url, domain, clean_full_name_lower,
                    clean_company, source_batch_id, source_batch_name, source_lead_id,
                    entry_type, delivered_at, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, NULL, 'manual_suppression', %s, %s)
                """,
                (
                    client_id,
                    email,
                    linkedin,
                    domain,
                    clean_full.lower(),
                    company,
                    label,
                    now,
                    now,
                ),
            )
            if email:
                existing_emails.add(email)
                emails_added += 1
            elif linkedin:
                existing_linkedins.add(linkedin)
                emails_added += 1
            elif domain:
                existing_domain_only.add(domain)
                domains_added += 1
    else:
        for line in re.split(r"[\r\n,;]+", text):
            token = line.strip()
            if not token:
                continue
            rows_read += 1

            em_match = _EMAIL_RE.search(token)
            if em_match:
                email = normalize_email(em_match.group(0))
                if not email or email in existing_emails:
                    skipped_existing += 1
                    continue
                domain = normalize_domain("", email)
                conn.execute(
                    """
                    INSERT INTO client_delivered_history (
                        client_id, email, linkedin_url, domain, clean_full_name_lower,
                        clean_company, source_batch_id, source_batch_name, source_lead_id,
                        entry_type, delivered_at, created_at
                    ) VALUES (%s, %s, '', %s, '', '', NULL, %s, NULL, 'manual_suppression', %s, %s)
                    """,
                    (client_id, email, domain, label, now, now),
                )
                existing_emails.add(email)
                emails_added += 1
                continue

            if "linkedin.com/" in token.lower():
                li = normalize_linkedin(token)
                if not li or li in existing_linkedins:
                    skipped_existing += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO client_delivered_history (
                        client_id, email, linkedin_url, domain, clean_full_name_lower,
                        clean_company, source_batch_id, source_batch_name, source_lead_id,
                        entry_type, delivered_at, created_at
                    ) VALUES (%s, '', %s, '', '', '', NULL, %s, NULL, 'manual_suppression', %s, %s)
                    """,
                    (client_id, li, label, now, now),
                )
                existing_linkedins.add(li)
                emails_added += 1
                continue

            if _DOMAIN_LIKE_RE.match(token):
                domain = normalize_domain(token, "")
                if not domain or domain in existing_domain_only:
                    skipped_existing += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO client_delivered_history (
                        client_id, email, linkedin_url, domain, clean_full_name_lower,
                        clean_company, source_batch_id, source_batch_name, source_lead_id,
                        entry_type, delivered_at, created_at
                    ) VALUES (%s, '', '', %s, '', '', NULL, %s, NULL, 'manual_suppression', %s, %s)
                    """,
                    (client_id, domain, label, now, now),
                )
                existing_domain_only.add(domain)
                domains_added += 1

    return {
        "rows_read": rows_read,
        "emails_added": emails_added,
        "domains_added": domains_added,
        "skipped_existing": skipped_existing,
    }


def _sync_skipped_client_companies(conn: psycopg.Connection, batch_id: int) -> int:
    """
    Sets domain_status='skipped_client' when ALL leads of a company in this batch
    are excluded by client memory (and none are active/delivered/bounced).
    Restores 'skipped_client' back to 'pending' if active leads appear again.
    """
    now = utc_now()
    rows = conn.execute(
        """
        SELECT c.id, c.domain_status,
               COUNT(l.id) FILTER (WHERE l.dedup_status = 'active' OR l.delivery_status IN ('delivered', 'bounced')) AS active_cnt,
               COUNT(l.id) FILTER (WHERE l.delivery_status = 'excluded_client_history') AS skipped_cnt
        FROM batch_companies c
        LEFT JOIN leads l ON l.company_id = c.id
        WHERE c.batch_id = %s
        GROUP BY c.id, c.domain_status
        """,
        (batch_id,),
    ).fetchall()

    skipped_companies = 0
    for r in rows:
        cid = int(r["id"])
        status = r["domain_status"]
        active_cnt = int(r["active_cnt"] or 0)
        skipped_cnt = int(r["skipped_cnt"] or 0)

        if active_cnt == 0 and skipped_cnt > 0:
            if status in ("pending", "skipped_client"):
                if status == "pending":
                    sample_lead = conn.execute(
                        """
                        SELECT extra_json FROM leads
                        WHERE company_id = %s AND delivery_status = 'excluded_client_history'
                        LIMIT 1
                        """,
                        (cid,),
                    ).fetchone()
                    reason = "Already delivered to this client"
                    if sample_lead:
                        ex = ensure_json(sample_lead["extra_json"], {})
                        reason = str(ex.get("client_memory_reason") or reason)
                    conn.execute(
                        """
                        UPDATE batch_companies
                        SET domain_status = 'skipped_client', fail_reason = %s, updated_at = %s
                        WHERE id = %s
                        """,
                        (reason, now, cid),
                    )
                skipped_companies += 1
        elif active_cnt > 0 and status == "skipped_client":
            conn.execute(
                """
                UPDATE batch_companies
                SET domain_status = 'pending', fail_reason = '', updated_at = %s
                WHERE id = %s
                """,
                (now, cid),
            )
    return skipped_companies


def recheck_batch_against_client_memory(conn: psycopg.Connection, batch_id: int) -> dict[str, int]:
    """Re-evaluate non-delivered leads of a batch when client_id is assigned or changed."""
    batch = conn.execute(
        "SELECT id, client_id, max_per_domain FROM batches WHERE id = %s",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise ValueError("Batch not found.")

    now = utc_now()
    max_per_domain = max(1, int(batch["max_per_domain"] or 2))
    client_id = batch["client_id"]

    memory = (
        load_client_memory(conn, int(client_id), exclude_batch_id=batch_id)
        if client_id is not None
        else None
    )

    leads = conn.execute(
        """
        SELECT l.id, l.email, l.linkedin_url, l.domain, l.clean_full_name,
               l.dedup_status, l.email_status, l.delivery_status, l.extra_json
        FROM leads l
        WHERE l.batch_id = %s
          AND l.delivery_status NOT IN ('delivered', 'bounced', 'excluded_dup')
        ORDER BY l.id ASC
        """,
        (batch_id,),
    ).fetchall()

    newly_blocked = 0
    restored = 0

    for lead in leads:
        lid = int(lead["id"])
        extra = ensure_json(lead["extra_json"], {})
        if not isinstance(extra, dict):
            extra = {}

        block_status = ""
        block_reason = ""
        if memory is not None:
            p_reason = memory.check_person(
                lead["email"], lead["linkedin_url"], lead["domain"], lead["clean_full_name"]
            )
            if p_reason:
                block_status = "duplicate_client_lead"
                block_reason = p_reason
            else:
                c_blocked, _, c_reason = memory.check_company(lead["domain"], max_per_domain)
                if c_blocked:
                    block_status = "duplicate_client_company"
                    block_reason = c_reason

        if block_status:
            if lead["delivery_status"] != "excluded_client_history" or lead["dedup_status"] != block_status:
                extra["client_memory_reason"] = block_reason
                conn.execute(
                    """
                    UPDATE leads
                    SET dedup_status = %s,
                        delivery_status = 'excluded_client_history',
                        extra_json = %s,
                        updated_at = %s
                    WHERE id = %s
                    """,
                    (block_status, jsonb(extra), now, lid),
                )
                newly_blocked += 1
        elif lead["delivery_status"] == "excluded_client_history":
            extra.pop("client_memory_reason", None)
            new_delivery = "excluded_email" if (not lead["email"] or lead["email_status"] in ("invalid", "risky", "hard_bounced", "catch_all_unverified")) else "candidate"
            conn.execute(
                """
                UPDATE leads
                SET dedup_status = 'active',
                    delivery_status = %s,
                    extra_json = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (new_delivery, jsonb(extra), now, lid),
            )
            restored += 1

    skipped_companies = _sync_skipped_client_companies(conn, batch_id)
    return {
        "newly_blocked": newly_blocked,
        "restored": restored,
        "skipped_companies": skipped_companies,
    }
