from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import psycopg

from app.config import settings
from app.db import db_session, ensure_json, get_effective_dry_run, jsonb, utc_now
from app.job_runner import JobContext
from app.pipeline.client_memory import load_client_memory


def _is_cache_fresh(verified_at: Any, ttl_days: int) -> bool:
    if not verified_at:
        return False
    try:
        if isinstance(verified_at, datetime):
            dt = verified_at
        else:
            dt = datetime.fromisoformat(str(verified_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - dt < timedelta(days=ttl_days)
    except ValueError:
        return False


def _map_reoon_result(result_str: str) -> str:
    low = (result_str or "").strip().lower()
    if low in ("safe", "valid"):
        return "verified"
    if low == "catch_all":
        return "catch_all_unverified"
    if low in ("invalid", "disabled", "disposable", "spamtrap"):
        return "invalid"
    return "risky"


def _map_bb_result(result_str: str) -> str:
    low = (result_str or "").strip().lower()
    if low == "deliverable":
        return "catch_all_safe"
    if low == "undeliverable":
        return "invalid"
    if low == "risky":
        return "risky"
    return "catch_all_unverified"


def _simulate_reoon(email: str) -> tuple[str, dict[str, Any]]:
    low = email.lower()
    if "invalid" in low or "bad@" in low or "bounce" in low:
        return "invalid", {"status": "invalid", "simulated": True}
    if "catchall" in low or "catch-all" in low:
        return "catch_all", {"status": "catch_all", "simulated": True}
    h = int(hashlib.md5(low.encode("utf-8")).hexdigest()[:8], 16) % 100
    if h < 66:
        return "safe", {"status": "safe", "simulated": True}
    if h < 86:
        return "catch_all", {"status": "catch_all", "simulated": True}
    if h < 95:
        return "invalid", {"status": "invalid", "simulated": True}
    return "unknown", {"status": "unknown", "simulated": True}


def _simulate_bb(email: str) -> tuple[str, dict[str, Any]]:
    h = int(hashlib.sha1(email.lower().encode("utf-8")).hexdigest()[:8], 16) % 100
    if h < 65:
        return "deliverable", {"result": "deliverable", "simulated": True}
    if h < 85:
        return "undeliverable", {"result": "undeliverable", "simulated": True}
    return "risky", {"result": "risky", "simulated": True}


async def _call_reoon(client: httpx.AsyncClient, email: str) -> tuple[str, dict[str, Any]]:
    api_key = settings.reoon_api_key.strip()
    if not api_key:
        raise RuntimeError("REOON_API_KEY is not configured in .env.")
    mode = settings.reoon_mode.strip().lower() or "power"
    if mode not in ("power", "quick"):
        mode = "power"
    resp = await client.get(
        "https://emailverifier.reoon.com/api/v1/verify",
        params={"email": email, "key": api_key, "mode": mode},
        timeout=httpx.Timeout(30.0),
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Reoon HTTP {resp.status_code}: {resp.text[:160]}")
    data = resp.json()
    reoon_status = str(data.get("status") or "unknown").strip().lower()
    if reoon_status == "error" or (data.get("detail") and "status" not in data):
        raise RuntimeError(f"Reoon API error: {data.get('reason') or data.get('detail') or data}")
    return reoon_status, data


async def _call_bounceban(client: httpx.AsyncClient, email: str) -> tuple[str, dict[str, Any]]:
    api_key = settings.bounceban_api_key.strip()
    if not api_key:
        raise RuntimeError("BOUNCEBAN_API_KEY is not configured in .env.")
    headers = {"Authorization": api_key}
    resp = await client.get(
        "https://api.bounceban.com/v1/verify/single",
        params={"email": email},
        headers=headers,
        timeout=httpx.Timeout(25.0),
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"BounceBan HTTP {resp.status_code}: {resp.text[:160]}")
    data = resp.json()
    status = str(data.get("status") or "").lower()
    verify_id = data.get("id")

    attempts = 0
    while status in ("verifying", "pending") and verify_id and attempts < 9:
        await asyncio.sleep(5)
        attempts += 1
        poll = await client.get(
            "https://api.bounceban.com/v1/verify/single/status",
            params={"id": verify_id},
            headers=headers,
            timeout=httpx.Timeout(20.0),
        )
        if poll.status_code >= 400:
            break
        data = poll.json()
        status = str(data.get("status") or "").lower()

    result = str(data.get("result") or "unknown").strip().lower()
    return result, data


def _select_buffer_candidates(
    conn: psycopg.Connection, batch_id: int
) -> tuple[list[dict[str, Any]], int, bool]:
    batch = conn.execute(
        "SELECT client_id, max_per_domain, verify_buffer, use_bounceban FROM batches WHERE id = %s",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise RuntimeError("Batch not found.")

    max_per_domain = int(batch["max_per_domain"])
    verify_buffer = int(batch["verify_buffer"])
    buffer_limit = max_per_domain + verify_buffer
    use_bb = bool(batch["use_bounceban"])

    memory = (
        load_client_memory(conn, int(batch["client_id"]), exclude_batch_id=batch_id)
        if batch["client_id"] is not None
        else None
    )

    rows = conn.execute(
        """
        SELECT l.id, l.email, l.domain, l.email_status, l.delivery_status, l.seniority_rank
        FROM leads l
        JOIN batch_companies c ON c.id = l.company_id
        WHERE l.batch_id = %s
          AND l.dedup_status = 'active'
          AND l.email != ''
          AND c.domain_status = 'alive'
          AND c.icp_status IN ('approved', 'manual_approved')
          AND l.delivery_status NOT IN ('bounced', 'excluded_client_history')
        ORDER BY l.domain ASC, l.seniority_rank ASC, l.id ASC
        """,
        (batch_id,),
    ).fetchall()

    selected: list[dict[str, Any]] = []
    domain_counts: dict[str, int] = {}
    for r in rows:
        d = r["domain"] or "__nodomain__"
        limit = buffer_limit
        if memory is not None and d != "__nodomain__" and memory.dedup_company_mode == "cumulative_cap":
            blocked, remaining, _ = memory.check_company(d, max_per_domain)
            if blocked or remaining == 0:
                continue
            limit = remaining + verify_buffer

        cnt = domain_counts.get(d, 0)
        if cnt >= limit:
            continue
        domain_counts[d] = cnt + 1
        if r["email_status"] == "pending":
            selected.append(dict(r))
        elif use_bb and r["email_status"] == "catch_all_unverified":
            selected.append(dict(r))

    return selected, buffer_limit, use_bb


def _upsert_email_cache(
    conn: psycopg.Connection,
    email: str,
    mv_status: str,
    mv_raw: dict[str, Any],
    bb_status: str,
    bb_raw: dict[str, Any],
    final_status: str,
    hard_bounced: bool = False,
) -> None:
    conn.execute(
        """
        INSERT INTO email_cache (
            email, mv_status, mv_raw_json, bb_status, bb_raw_json,
            final_status, hard_bounced, verified_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (email) DO UPDATE SET
            mv_status = COALESCE(NULLIF(EXCLUDED.mv_status, ''), email_cache.mv_status),
            mv_raw_json = CASE WHEN EXCLUDED.mv_raw_json != '{}'::jsonb THEN EXCLUDED.mv_raw_json ELSE email_cache.mv_raw_json END,
            bb_status = COALESCE(NULLIF(EXCLUDED.bb_status, ''), email_cache.bb_status),
            bb_raw_json = CASE WHEN EXCLUDED.bb_raw_json != '{}'::jsonb THEN EXCLUDED.bb_raw_json ELSE email_cache.bb_raw_json END,
            final_status = EXCLUDED.final_status,
            hard_bounced = CASE WHEN email_cache.hard_bounced = TRUE THEN TRUE ELSE EXCLUDED.hard_bounced END,
            verified_at = EXCLUDED.verified_at
        """,
        (
            email,
            mv_status,
            jsonb(mv_raw),
            bb_status,
            jsonb(bb_raw),
            final_status,
            hard_bounced,
            utc_now(),
        ),
    )


def _apply_lead_email_status(conn: psycopg.Connection, lead_id: int, final_status: str) -> None:
    now = utc_now()
    if final_status in ("invalid", "risky", "hard_bounced", "catch_all_unverified"):
        conn.execute(
            """
            UPDATE leads
            SET email_status = %s,
                delivery_status = CASE
                    WHEN delivery_status IN ('candidate', 'reserve') THEN 'excluded_email'
                    ELSE delivery_status
                END,
                updated_at = %s
            WHERE id = %s
            """,
            (final_status, now, lead_id),
        )
    else:
        conn.execute(
            """
            UPDATE leads
            SET email_status = %s,
                delivery_status = CASE
                    WHEN delivery_status = 'excluded_email' THEN 'candidate'
                    ELSE delivery_status
                END,
                updated_at = %s
            WHERE id = %s
            """,
            (final_status, now, lead_id),
        )


async def run_verify_emails(ctx: JobContext) -> None:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        candidates, buffer_limit, use_bb = _select_buffer_candidates(conn, ctx.batch_id)

    if not candidates:
        await ctx.set_total(0, "No pending emails left to verify for approved companies.")
        return

    if not dry_run:
        need_reoon = any(c["email_status"] == "pending" for c in candidates)
        if need_reoon and not settings.reoon_api_key.strip():
            raise RuntimeError(
                "REOON_API_KEY is not configured in .env. Add your key or switch to DRY-RUN mode."
            )
        if use_bb and not settings.bounceban_api_key.strip():
            raise RuntimeError(
                "BounceBan is enabled, but BOUNCEBAN_API_KEY is not configured in .env."
            )

    mode_str = "test mode (simulated)" if dry_run else "live mode (API)"
    bb_str = "ON" if use_bb else "OFF"
    await ctx.set_total(
        len(candidates),
        f"Verifying {len(candidates)} emails (buffer={buffer_limit}/domain, BounceBan={bb_str}) in {mode_str}...",
    )

    sem = asyncio.Semaphore(10)
    counters = {
        "verified": 0,
        "catch_all_safe": 0,
        "catch_all_unverified": 0,
        "invalid": 0,
        "risky": 0,
        "cache_hits": 0,
    }

    async with httpx.AsyncClient() as client:

        async def _worker(lead: dict[str, Any]) -> None:
            if ctx.is_cancelled:
                return
            async with sem:
                if ctx.is_cancelled:
                    return
                email = lead["email"]
                lead_id = int(lead["id"])

                try:
                    cached_row = None
                    with db_session() as conn:
                        row = conn.execute(
                            "SELECT * FROM email_cache WHERE email = %s", (email,)
                        ).fetchone()
                        if row:
                            cached_row = dict(row)

                    # Global hard bounce permanently blocks
                    if cached_row and bool(cached_row.get("hard_bounced")):
                        with db_session() as conn:
                            _apply_lead_email_status(conn, lead_id, "hard_bounced")
                        counters["invalid"] += 1
                        counters["cache_hits"] += 1
                        await ctx.advance(True, f"[blacklist] {email} -> hard_bounced")
                        return

                    fresh = bool(
                        cached_row
                        and _is_cache_fresh(cached_row.get("verified_at"), settings.cache_ttl_days)
                    )

                    mv_status = str(cached_row.get("mv_status") or "") if fresh else ""
                    mv_raw = ensure_json(cached_row.get("mv_raw_json"), {}) if fresh else {}
                    bb_status = str(cached_row.get("bb_status") or "") if fresh else ""
                    bb_raw = ensure_json(cached_row.get("bb_raw_json"), {}) if fresh else {}
                    used_cache = False

                    if not mv_status:
                        if dry_run:
                            mv_status, mv_raw = _simulate_reoon(email)
                            await asyncio.sleep(0.015)
                        else:
                            mv_status, mv_raw = await _call_reoon(client, email)
                    else:
                        used_cache = True

                    final_status = _map_reoon_result(mv_status)

                    if mv_status == "catch_all" and use_bb:
                        if not bb_status:
                            if dry_run:
                                bb_status, bb_raw = _simulate_bb(email)
                                await asyncio.sleep(0.015)
                            else:
                                bb_status, bb_raw = await _call_bounceban(client, email)
                            used_cache = False
                        final_status = _map_bb_result(bb_status)

                    if used_cache:
                        counters["cache_hits"] += 1

                    with db_session() as conn:
                        _upsert_email_cache(
                            conn,
                            email=email,
                            mv_status=mv_status,
                            mv_raw=mv_raw,
                            bb_status=bb_status,
                            bb_raw=bb_raw,
                            final_status=final_status,
                            hard_bounced=False,
                        )
                        _apply_lead_email_status(conn, lead_id, final_status)

                    if final_status in counters:
                        counters[final_status] += 1
                    tag = "[cache] " if used_cache else ""
                    await ctx.advance(True, f"{tag}{email} -> {final_status}")
                except Exception as exc:
                    await ctx.advance(False, f"{email} -> error: {exc}")

        await asyncio.gather(*(_worker(c) for c in candidates))

    await ctx.log(
        "Verification complete: "
        f"{counters['verified']} valid, "
        f"{counters['catch_all_safe']} catch-all safe, "
        f"{counters['catch_all_unverified']} catch-all skipped, "
        f"{counters['invalid']} invalid, "
        f"{counters['risky']} risky "
        f"({counters['cache_hits']} from cache)."
    )
