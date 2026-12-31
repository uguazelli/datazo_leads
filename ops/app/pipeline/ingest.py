from __future__ import annotations

import csv
import io
import re
from typing import Any

import psycopg

from app.db import ensure_json, jsonb, utc_now
from app.pipeline.client_memory import (
    _sync_skipped_client_companies,
    load_client_memory,
)
from app.pipeline.hygiene import (
    clean_company_name,
    clean_person_name,
    clean_title,
    normalize_domain,
    normalize_email,
    normalize_linkedin,
)

# Flexible header aliases (lowercased, stripped) -> canonical key
_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "first_name": ("first name", "firstname", "first_name", "nome"),
    "last_name": ("last name", "lastname", "last_name", "sobrenome"),
    "full_name": ("name", "full name", "contact name", "nome completo"),
    "title": ("title", "job title", "cargo", "position"),
    "company": ("company", "company name", "company name for emails", "organization", "empresa"),
    "email": ("email", "e-mail", "work email", "email address"),
    "website": ("website", "company website", "domain", "company domain", "site", "url"),
    "linkedin": ("person linkedin url", "linkedin url", "linkedin", "linkedin profile"),
    "employees": ("# employees", "employees", "company size", "employee count", "funcionários", "porte"),
    "industry": ("industry", "setor", "company industry"),
    "city": ("city", "cidade", "company city"),
    "state": ("state", "estado", "company state"),
    "country": ("country", "país", "pais", "company country"),
    "seniority": ("seniority", "senioridade"),
    "job_change": ("job change", "recent job change", "mudança de cargo", "new in role"),
    "technologies": ("technologies", "tech stack", "tecnologias"),
    "stage": ("stage", "funding stage", "latest funding", "estágio"),
    "funding_amount": ("latest funding amount", "last funding amount", "total funding", "funding amount", "valor captado"),
    "funding_date": ("last raised at", "latest funding date", "funding date", "data da rodada"),
    "keywords": ("keywords", "company keywords"),
    "phone": ("corporate phone", "work direct phone", "mobile phone", "phone", "telefone"),
}


def decode_csv_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _build_column_map(headers: list[str]) -> dict[str, str]:
    normalized = {h.strip().lower(): h for h in headers if h is not None}
    mapping: dict[str, str] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                mapping[canonical] = normalized[alias]
                break
    return mapping


def compute_seniority_rank(title: str, seniority_col: str, target_titles: list[str]) -> int:
    t_low = (title or "").lower()
    s_low = (seniority_col or "").lower()

    if any(k in t_low for k in ("founder", "co-founder", "cofounder", "owner", "ceo", "chief executive", "sócio", "socio", "presidente")):
        base = 10
    elif re.search(r"\b(cto|cfo|coo|cmo|cro|cpo|ciso|cio|chief\b)", t_low) or "c_suite" in s_low or "c-level" in s_low:
        base = 20
    elif re.search(r"\b(svp|evp|vp|vice president|vice-presidente)\b", t_low) or "vp" in s_low:
        base = 30
    elif "head of" in t_low or re.search(r"\bhead\b", t_low):
        base = 35
    elif re.search(r"\b(director|diretor|diretora)\b", t_low) or "director" in s_low:
        base = 40
    elif re.search(r"\b(manager|gerente|lead|líder|lider)\b", t_low) or "manager" in s_low:
        base = 55
    else:
        base = 70

    # Bonus if title matches one of the client's target titles
    cleaned_targets = [tt.strip().lower() for tt in target_titles if tt and tt.strip()]
    if cleaned_targets:
        if any(tt in t_low for tt in cleaned_targets):
            base = max(1, base - 12)
        else:
            for tt in cleaned_targets:
                tokens = [w for w in re.split(r"[\s,/]+", tt) if len(w) >= 3]
                if tokens and all(tok in t_low for tok in tokens):
                    base = max(1, base - 8)
                    break
    return base


def _get_cell(row: dict[str, Any], col_map: dict[str, str], key: str) -> str:
    col = col_map.get(key)
    if not col:
        return ""
    val = row.get(col)
    return str(val).strip() if val is not None else ""


def _build_location(city: str, state: str, country: str) -> str:
    parts = [p for p in (city, state, country) if p]
    return ", ".join(parts)


def ingest_apollo_csv(
    conn: psycopg.Connection,
    batch_id: int,
    csv_text: str,
) -> dict[str, Any]:
    batch = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError(f"Batch {batch_id} not found.")

    target_titles = ensure_json(batch.get("target_titles_json"), [])
    max_per_domain = max(1, int(batch.get("max_per_domain") or 2))
    client_id = batch.get("client_id")

    memory = (
        load_client_memory(conn, int(client_id), exclude_batch_id=batch_id)
        if client_id is not None
        else None
    )

    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing a header row.")

    col_map = _build_column_map(list(reader.fieldnames))
    used_cols = set(col_map.values())

    # Preload existing identifiers in this batch for safe multi-CSV append deduplication
    existing_emails: set[str] = set()
    existing_linkedins: set[str] = set()
    existing_people: set[tuple[str, str]] = set()
    for r in conn.execute(
        "SELECT email, linkedin_url, domain, clean_full_name FROM leads WHERE batch_id = %s",
        (batch_id,),
    ).fetchall():
        if r["email"]:
            existing_emails.add(r["email"])
        if r["linkedin_url"]:
            existing_linkedins.add(r["linkedin_url"])
        if r["domain"] and r["clean_full_name"]:
            existing_people.add((r["domain"], r["clean_full_name"].lower()))

    # Global hard bounce blacklist
    bounced_set: set[str] = {
        r["email"]
        for r in conn.execute("SELECT email FROM email_cache WHERE hard_bounced = TRUE").fetchall()
    }

    now = utc_now()
    stats = {
        "rows_read": 0,
        "inserted_active": 0,
        "duplicates_email": 0,
        "duplicates_linkedin": 0,
        "duplicates_person": 0,
        "skipped_client_leads": 0,
        "skipped_client_companies": 0,
        "globally_bounced": 0,
        "companies_created": 0,
    }

    company_id_cache: dict[str, int] = {
        r["domain"]: int(r["id"])
        for r in conn.execute(
            "SELECT id, domain FROM batch_companies WHERE batch_id = %s", (batch_id,)
        ).fetchall()
    }

    for raw_row in reader:
        if not any(str(v or "").strip() for v in raw_row.values()):
            continue
        stats["rows_read"] += 1

        raw_first = _get_cell(raw_row, col_map, "first_name")
        raw_last = _get_cell(raw_row, col_map, "last_name")
        raw_full = _get_cell(raw_row, col_map, "full_name")
        raw_title = _get_cell(raw_row, col_map, "title")
        raw_company = _get_cell(raw_row, col_map, "company")
        raw_email = _get_cell(raw_row, col_map, "email")
        raw_website = _get_cell(raw_row, col_map, "website")
        raw_linkedin = _get_cell(raw_row, col_map, "linkedin")
        employees = _get_cell(raw_row, col_map, "employees")
        industry = _get_cell(raw_row, col_map, "industry")
        city = _get_cell(raw_row, col_map, "city")
        state = _get_cell(raw_row, col_map, "state")
        country = _get_cell(raw_row, col_map, "country")
        seniority_col = _get_cell(raw_row, col_map, "seniority")

        clean_first, clean_last, clean_full = clean_person_name(raw_first, raw_last, raw_full)
        t_clean = clean_title(raw_title)
        c_clean = clean_company_name(raw_company)
        email = normalize_email(raw_email)
        domain = normalize_domain(raw_website, email)
        linkedin = normalize_linkedin(raw_linkedin)

        # Extra Apollo metadata
        extra: dict[str, Any] = {}
        for extra_key in ("job_change", "technologies", "stage", "funding_amount", "funding_date", "keywords", "phone"):
            val = _get_cell(raw_row, col_map, extra_key)
            if val:
                extra[extra_key] = val
        for orig_col, orig_val in raw_row.items():
            if orig_col and orig_col not in used_cols and str(orig_val or "").strip():
                extra[orig_col.strip()] = str(orig_val).strip()

        # Deduplication: 1) same batch, 2) client memory (person), 3) client memory (company)
        dedup_status = "active"
        if email and email in existing_emails:
            dedup_status = "duplicate_email"
            stats["duplicates_email"] += 1
        elif linkedin and linkedin in existing_linkedins:
            dedup_status = "duplicate_linkedin"
            stats["duplicates_linkedin"] += 1
        elif domain and clean_full and (domain, clean_full.lower()) in existing_people:
            dedup_status = "duplicate_person"
            stats["duplicates_person"] += 1
        else:
            if email:
                existing_emails.add(email)
            if linkedin:
                existing_linkedins.add(linkedin)
            if domain and clean_full:
                existing_people.add((domain, clean_full.lower()))

            if memory is not None:
                person_reason = memory.check_person(email, linkedin, domain, clean_full)
                if person_reason:
                    dedup_status = "duplicate_client_lead"
                    extra["client_memory_reason"] = person_reason
                    stats["skipped_client_leads"] += 1
                else:
                    comp_blocked, _, comp_reason = memory.check_company(domain, max_per_domain)
                    if comp_blocked:
                        dedup_status = "duplicate_client_company"
                        extra["client_memory_reason"] = comp_reason
                        stats["skipped_client_leads"] += 1

        # Ensure batch_company exists for valid domains
        company_id: int | None = None
        if domain:
            company_id = company_id_cache.get(domain)
            if company_id is None:
                row_comp = conn.execute(
                    """
                    INSERT INTO batch_companies (
                        batch_id, domain, raw_company_name, clean_company_name,
                        industry, employees, location, domain_status, icp_status, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', 'pending', %s)
                    RETURNING id
                    """,
                    (
                        batch_id,
                        domain,
                        raw_company,
                        c_clean or domain,
                        industry,
                        employees,
                        _build_location(city, state, country),
                        now,
                    ),
                ).fetchone()
                company_id = int(row_comp["id"])
                company_id_cache[domain] = company_id
                stats["companies_created"] += 1

        # Delivery & initial email status
        email_status = "pending"
        delivery_status = "candidate"
        if dedup_status in ("duplicate_client_lead", "duplicate_client_company"):
            delivery_status = "excluded_client_history"
        elif dedup_status != "active":
            delivery_status = "excluded_dup"
        elif not email:
            email_status = "invalid"
            delivery_status = "excluded_email"
        elif email in bounced_set:
            email_status = "hard_bounced"
            delivery_status = "excluded_email"
            stats["globally_bounced"] += 1
        else:
            stats["inserted_active"] += 1

        seniority_rank = compute_seniority_rank(t_clean, seniority_col, target_titles)

        conn.execute(
            """
            INSERT INTO leads (
                batch_id, company_id,
                raw_first_name, raw_last_name, raw_title, raw_company,
                clean_first_name, clean_last_name, clean_full_name, clean_title, clean_company,
                email, domain, linkedin_url,
                city, state, country, employees, industry,
                seniority_rank, dedup_status, email_status, delivery_status,
                extra_json, created_at, updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                batch_id,
                company_id,
                raw_first,
                raw_last,
                raw_title,
                raw_company,
                clean_first,
                clean_last,
                clean_full,
                t_clean,
                c_clean,
                email,
                domain,
                linkedin,
                city,
                state,
                country,
                employees,
                industry,
                seniority_rank,
                dedup_status,
                email_status,
                delivery_status,
                jsonb(extra),
                now,
                now,
            ),
        )

    # Mark domains whose leads are 100% excluded by client memory so Steps 2-5 skip them completely
    if memory is not None:
        stats["skipped_client_companies"] = _sync_skipped_client_companies(conn, batch_id)

    conn.execute(
        "UPDATE batches SET status = 'ingested', updated_at = %s WHERE id = %s",
        (now, batch_id),
    )
    return stats
