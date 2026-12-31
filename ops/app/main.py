from __future__ import annotations

import asyncio
import base64
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import get_integrations_status, settings
from app.db import (
    check_db_health,
    close_pools,
    db_session,
    get_batch_stats,
    get_cache_stats,
    get_effective_dry_run,
    init_db,
    jsonb,
    serialize_batch,
    serialize_client,
    serialize_company,
    serialize_job,
    serialize_lead,
    set_effective_dry_run,
    to_iso,
    utc_now,
)
from app.job_runner import job_manager
from app.pipeline.allocate import run_allocate_and_signals
from app.pipeline.client_memory import (
    VALID_DEDUP_MODES,
    VALID_SIGNAL_LANGUAGES,
    import_client_suppressions,
    recheck_batch_against_client_memory,
    record_delivered_leads,
)
from app.pipeline.domains import run_check_domains
from app.pipeline.email_verify import run_verify_emails
from app.pipeline.export import (
    DEFAULT_WEBHOOK_MAPPING,
    build_csv,
    build_qa_summary_csv,
    build_qa_summary_rows,
    build_rejected_audit_csv,
    export_to_google_sheets,
    export_to_webhook,
    save_csv_to_output,
    save_delivery_pack_to_output,
)
from app.pipeline.icp_ai import run_icp_classification
from app.pipeline.ingest import decode_csv_bytes, ingest_apollo_csv
from app.pipeline.replace import (
    commit_replacements,
    parse_bounced_emails,
    preview_replacements,
)
from app.pipeline.signals import build_signal_candidates_for_lead

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
SAMPLE_CSV_PATH = BASE_DIR / "sample_apollo.csv"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    try:
        yield
    finally:
        close_pools()


app = FastAPI(title="Datazo Ops", version="2.0.0", lifespan=lifespan)


@app.middleware("http")
async def basic_auth_middleware(request: Request, call_next):
    if request.url.path == "/healthz" or not settings.basic_auth_enabled:
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
            user, password = decoded.split(":", 1)
            user_ok = secrets.compare_digest(user, settings.basic_auth_user)
            pass_ok = secrets.compare_digest(password, settings.basic_auth_password)
            if user_ok and pass_ok:
                return await call_next(request)
        except Exception:
            pass

    return Response(
        content="Authentication required",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Datazo Ops"'},
    )


if WEB_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------

class DryRunToggle(BaseModel):
    enabled: bool


class ClientCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    default_icp_prompt: str = ""
    default_negative_icp: str = ""
    default_target_titles: str = ""
    default_max_per_domain: int = Field(default=2, ge=1, le=20)
    default_use_bounceban: bool = False
    default_sheet_url: str = ""
    default_webhook_url: str = ""
    dedup_company_mode: str = "exclude_company"
    company_cooldown_days: int = Field(default=0, ge=0, le=3650)
    signal_keywords: str = ""
    signal_language: str = "en"


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    default_icp_prompt: str | None = None
    default_negative_icp: str | None = None
    default_target_titles: str | None = None
    default_max_per_domain: int | None = Field(default=None, ge=1, le=20)
    default_use_bounceban: bool | None = None
    default_sheet_url: str | None = None
    default_webhook_url: str | None = None
    dedup_company_mode: str | None = None
    company_cooldown_days: int | None = Field(default=None, ge=0, le=3650)
    signal_keywords: str | None = None
    signal_language: str | None = None


class SuppressionImportRequest(BaseModel):
    raw_text: str = ""
    source_label: str = "Manual suppression"


class BatchCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    client_id: int | None = None
    target_count: int = Field(default=500, ge=1, le=50000)
    icp_prompt: str = ""
    negative_icp: str = ""
    target_titles: list[str] = Field(default_factory=list)
    max_per_domain: int = Field(default=2, ge=1, le=20)
    verify_buffer: int = Field(default=2, ge=0, le=10)
    use_bounceban: bool = False
    signal_language: str | None = None
    sheet_url: str = ""
    webhook_url: str = ""
    field_mapping: dict[str, str] = Field(default_factory=dict)


class BatchUpdate(BaseModel):
    name: str | None = None
    client_id: int | None = None
    clear_client: bool = False
    target_count: int | None = Field(default=None, ge=1, le=50000)
    icp_prompt: str | None = None
    negative_icp: str | None = None
    target_titles: list[str] | None = None
    max_per_domain: int | None = Field(default=None, ge=1, le=20)
    verify_buffer: int | None = Field(default=None, ge=0, le=10)
    use_bounceban: bool | None = None
    signal_language: str | None = None
    sheet_url: str | None = None
    webhook_url: str | None = None
    field_mapping: dict[str, str] | None = None


class CompanyPatch(BaseModel):
    icp_status: str | None = None
    icp_reason: str | None = None
    business_summary: str | None = None
    website_hook: str | None = None


class LeadPatch(BaseModel):
    buying_signal: str | None = None
    signal_source: str | None = None
    signal_category: str | None = None
    signal_url: str | None = None
    delivery_status: str | None = None


class SheetsExportRequest(BaseModel):
    sheet_url: str = ""


class WebhookExportRequest(BaseModel):
    webhook_url: str = ""
    field_mapping: dict[str, str] | None = None


class ReplaceRequest(BaseModel):
    raw_text: str = ""
    sync_sheets: bool = False


# ---------------------------------------------------------------------------
# Health, UI root & settings
# ---------------------------------------------------------------------------

@app.get("/healthz", include_in_schema=False)
def healthz() -> Response:
    ok = check_db_health()
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ok" if ok else "error", "database": "ok" if ok else "unreachable"},
    )


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_file = WEB_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Web interface not found.")
    return FileResponse(str(index_file))


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    with db_session() as conn:
        cache = get_cache_stats(conn)
    return {
        "status": "ok",
        "dry_run": get_effective_dry_run(),
        "cache_ttl_days": settings.cache_ttl_days,
        "signals_cache_ttl_days": settings.signals_cache_ttl_days,
        "integrations": get_integrations_status(),
        "cache": cache,
        "default_webhook_mapping": DEFAULT_WEBHOOK_MAPPING,
    }


@app.post("/api/settings/dry-run")
def api_toggle_dry_run(body: DryRunToggle) -> dict[str, Any]:
    val = set_effective_dry_run(body.enabled)
    return {"dry_run": val}


@app.get("/api/cache/stats")
def api_cache_stats() -> dict[str, Any]:
    with db_session() as conn:
        return get_cache_stats(conn)


# ---------------------------------------------------------------------------
# Clients & Retainer Memory
# ---------------------------------------------------------------------------

@app.get("/api/clients")
def api_list_clients() -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM clients ORDER BY name ASC").fetchall()
        return [serialize_client(r, conn) for r in rows]


@app.post("/api/clients", status_code=201)
def api_create_client(body: ClientCreate) -> dict[str, Any]:
    if body.dedup_company_mode not in VALID_DEDUP_MODES:
        raise HTTPException(status_code=400, detail=f"Invalid dedup_company_mode. Use one of: {', '.join(VALID_DEDUP_MODES)}")
    if body.signal_language not in VALID_SIGNAL_LANGUAGES:
        raise HTTPException(status_code=400, detail=f"Invalid signal_language. Use one of: {', '.join(VALID_SIGNAL_LANGUAGES)}")

    with db_session() as conn:
        existing = conn.execute("SELECT id FROM clients WHERE name = %s", (body.name.strip(),)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="A client with this name already exists.")
        row = conn.execute(
            """
            INSERT INTO clients (
                name, default_icp_prompt, default_negative_icp, default_target_titles,
                default_max_per_domain, default_use_bounceban, default_sheet_url,
                default_webhook_url, dedup_company_mode, company_cooldown_days,
                signal_keywords, signal_language, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                body.name.strip(),
                body.default_icp_prompt.strip(),
                body.default_negative_icp.strip(),
                body.default_target_titles.strip(),
                body.default_max_per_domain,
                bool(body.default_use_bounceban),
                body.default_sheet_url.strip(),
                body.default_webhook_url.strip(),
                body.dedup_company_mode,
                body.company_cooldown_days,
                body.signal_keywords.strip(),
                body.signal_language,
                utc_now(),
            ),
        ).fetchone()
        return serialize_client(row, conn)


@app.patch("/api/clients/{client_id}")
def api_update_client(client_id: int, body: ClientUpdate) -> dict[str, Any]:
    if body.dedup_company_mode is not None and body.dedup_company_mode not in VALID_DEDUP_MODES:
        raise HTTPException(status_code=400, detail="Invalid dedup_company_mode.")
    if body.signal_language is not None and body.signal_language not in VALID_SIGNAL_LANGUAGES:
        raise HTTPException(status_code=400, detail="Invalid signal_language.")

    with db_session() as conn:
        row = conn.execute("SELECT * FROM clients WHERE id = %s", (client_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Client not found.")

        updates: dict[str, Any] = {}
        if body.name is not None:
            dup = conn.execute(
                "SELECT id FROM clients WHERE name = %s AND id != %s",
                (body.name.strip(), client_id),
            ).fetchone()
            if dup:
                raise HTTPException(status_code=409, detail="Another client with this name already exists.")
            updates["name"] = body.name.strip()
        if body.default_icp_prompt is not None:
            updates["default_icp_prompt"] = body.default_icp_prompt.strip()
        if body.default_negative_icp is not None:
            updates["default_negative_icp"] = body.default_negative_icp.strip()
        if body.default_target_titles is not None:
            updates["default_target_titles"] = body.default_target_titles.strip()
        if body.default_max_per_domain is not None:
            updates["default_max_per_domain"] = body.default_max_per_domain
        if body.default_use_bounceban is not None:
            updates["default_use_bounceban"] = bool(body.default_use_bounceban)
        if body.default_sheet_url is not None:
            updates["default_sheet_url"] = body.default_sheet_url.strip()
        if body.default_webhook_url is not None:
            updates["default_webhook_url"] = body.default_webhook_url.strip()
        if body.dedup_company_mode is not None:
            updates["dedup_company_mode"] = body.dedup_company_mode
        if body.company_cooldown_days is not None:
            updates["company_cooldown_days"] = body.company_cooldown_days
        if body.signal_keywords is not None:
            updates["signal_keywords"] = body.signal_keywords.strip()
        if body.signal_language is not None:
            updates["signal_language"] = body.signal_language

        if updates:
            set_clause = ", ".join(f"{k} = %s" for k in updates)
            conn.execute(
                f"UPDATE clients SET {set_clause} WHERE id = %s",
                [*updates.values(), client_id],
            )
        updated = conn.execute("SELECT * FROM clients WHERE id = %s", (client_id,)).fetchone()
        return serialize_client(updated, conn)


@app.delete("/api/clients/{client_id}")
def api_delete_client(client_id: int) -> dict[str, bool]:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM clients WHERE id = %s", (client_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Client not found.")
    return {"deleted": True}


@app.get("/api/clients/{client_id}/history")
def api_list_client_history(
    client_id: int,
    q: str = Query(default=""),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[dict[str, Any]]:
    clauses = ["client_id = %s"]
    params: list[Any] = [client_id]
    if q.strip():
        like = f"%{q.strip().lower()}%"
        clauses.append(
            "(LOWER(email) LIKE %s OR LOWER(domain) LIKE %s OR LOWER(clean_company) LIKE %s OR LOWER(source_batch_name) LIKE %s)"
        )
        params.extend([like, like, like, like])
    params.append(limit)
    with db_session() as conn:
        exists = conn.execute("SELECT id FROM clients WHERE id = %s", (client_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="Client not found.")
        rows = conn.execute(
            f"""
            SELECT * FROM client_delivered_history
            WHERE {' AND '.join(clauses)}
            ORDER BY delivered_at DESC, id DESC
            LIMIT %s
            """,
            params,
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["delivered_at"] = to_iso(d.get("delivered_at"))
            d["created_at"] = to_iso(d.get("created_at"))
            out.append(d)
        return out


@app.post("/api/clients/{client_id}/suppressions")
def api_import_suppressions(client_id: int, body: SuppressionImportRequest) -> dict[str, Any]:
    with db_session() as conn:
        try:
            res = import_client_suppressions(conn, client_id, body.raw_text, body.source_label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        c_row = conn.execute("SELECT * FROM clients WHERE id = %s", (client_id,)).fetchone()
        return {"import": res, "client": serialize_client(c_row, conn)}


@app.post("/api/clients/{client_id}/suppressions/upload")
async def api_upload_suppressions(
    client_id: int,
    file: UploadFile = File(...),
    source_label: str = Query(default=""),
) -> dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="File is empty.")
    text = decode_csv_bytes(raw_bytes)
    label = source_label.strip() or (file.filename or "Uploaded suppression CSV")
    with db_session() as conn:
        try:
            res = import_client_suppressions(conn, client_id, text, label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        c_row = conn.execute("SELECT * FROM clients WHERE id = %s", (client_id,)).fetchone()
        return {"import": res, "client": serialize_client(c_row, conn)}


@app.delete("/api/clients/{client_id}/history/{entry_id}")
def api_delete_client_history_entry(client_id: int, entry_id: int) -> dict[str, bool]:
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM client_delivered_history WHERE id = %s AND client_id = %s",
            (entry_id, client_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="History entry not found.")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Batches CRUD
# ---------------------------------------------------------------------------

@app.get("/api/batches")
def api_list_batches() -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM batches ORDER BY id DESC").fetchall()
        return [
            {
                **serialize_batch(r, conn),
                "is_running": job_manager.is_running(int(r["id"])),
            }
            for r in rows
        ]


@app.post("/api/batches", status_code=201)
def api_create_batch(body: BatchCreate) -> dict[str, Any]:
    now = utc_now()
    mapping = body.field_mapping or DEFAULT_WEBHOOK_MAPPING
    with db_session() as conn:
        signal_language = body.signal_language
        if body.client_id is not None:
            c_row = conn.execute(
                "SELECT id, signal_language FROM clients WHERE id = %s", (body.client_id,)
            ).fetchone()
            if c_row is None:
                raise HTTPException(status_code=404, detail="Selected client not found.")
            if not signal_language:
                signal_language = c_row["signal_language"] or "en"
        signal_language = signal_language or "en"
        if signal_language not in VALID_SIGNAL_LANGUAGES:
            raise HTTPException(status_code=400, detail="Invalid signal_language.")

        row = conn.execute(
            """
            INSERT INTO batches (
                client_id, name, target_count, icp_prompt, negative_icp,
                target_titles_json, max_per_domain, verify_buffer, use_bounceban,
                signal_language, sheet_url, webhook_url, field_mapping_json,
                status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'created', %s, %s)
            RETURNING *
            """,
            (
                body.client_id,
                body.name.strip(),
                body.target_count,
                body.icp_prompt,
                body.negative_icp,
                jsonb(body.target_titles),
                body.max_per_domain,
                body.verify_buffer,
                bool(body.use_bounceban),
                signal_language,
                body.sheet_url,
                body.webhook_url,
                jsonb(mapping),
                now,
                now,
            ),
        ).fetchone()
        return {**serialize_batch(row, conn), "is_running": False}


@app.get("/api/batches/{batch_id}")
def api_get_batch(batch_id: int) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Batch not found.")
        latest_job = conn.execute(
            "SELECT * FROM jobs WHERE batch_id = %s ORDER BY id DESC LIMIT 1", (batch_id,)
        ).fetchone()
        return {
            **serialize_batch(row, conn),
            "is_running": job_manager.is_running(batch_id),
            "latest_job": serialize_job(latest_job) if latest_job else None,
        }


@app.patch("/api/batches/{batch_id}")
def api_update_batch(batch_id: int, body: BatchUpdate) -> dict[str, Any]:
    if body.signal_language is not None and body.signal_language not in VALID_SIGNAL_LANGUAGES:
        raise HTTPException(status_code=400, detail="Invalid signal_language.")

    with db_session() as conn:
        row = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Batch not found.")

        fields: dict[str, Any] = {"updated_at": utc_now()}
        client_changed = False

        if body.clear_client:
            if row["client_id"] is not None:
                fields["client_id"] = None
                client_changed = True
        elif body.client_id is not None:
            c_exists = conn.execute("SELECT id FROM clients WHERE id = %s", (body.client_id,)).fetchone()
            if c_exists is None:
                raise HTTPException(status_code=404, detail="Selected client not found.")
            if row["client_id"] != body.client_id:
                fields["client_id"] = body.client_id
                client_changed = True

        if body.name is not None:
            fields["name"] = body.name.strip()
        if body.target_count is not None:
            fields["target_count"] = body.target_count
        if body.icp_prompt is not None:
            fields["icp_prompt"] = body.icp_prompt
        if body.negative_icp is not None:
            fields["negative_icp"] = body.negative_icp
        if body.target_titles is not None:
            fields["target_titles_json"] = jsonb(body.target_titles)
        if body.max_per_domain is not None:
            fields["max_per_domain"] = body.max_per_domain
        if body.verify_buffer is not None:
            fields["verify_buffer"] = body.verify_buffer
        if body.use_bounceban is not None:
            fields["use_bounceban"] = bool(body.use_bounceban)
        if body.signal_language is not None:
            fields["signal_language"] = body.signal_language
        if body.sheet_url is not None:
            fields["sheet_url"] = body.sheet_url.strip()
        if body.webhook_url is not None:
            fields["webhook_url"] = body.webhook_url.strip()
        if body.field_mapping is not None:
            fields["field_mapping_json"] = jsonb(body.field_mapping)

        set_clause = ", ".join(f"{k} = %s" for k in fields)
        conn.execute(
            f"UPDATE batches SET {set_clause} WHERE id = %s",
            [*fields.values(), batch_id],
        )

        memory_recheck = None
        if client_changed:
            memory_recheck = recheck_batch_against_client_memory(conn, batch_id)

        updated = conn.execute("SELECT * FROM batches WHERE id = %s", (batch_id,)).fetchone()
        out = {
            **serialize_batch(updated, conn),
            "is_running": job_manager.is_running(batch_id),
        }
        if memory_recheck is not None:
            out["memory_recheck"] = memory_recheck
        return out


@app.delete("/api/batches/{batch_id}")
def api_delete_batch(batch_id: int) -> dict[str, bool]:
    if job_manager.is_running(batch_id):
        raise HTTPException(status_code=409, detail="Cancel the running step before deleting this batch.")
    with db_session() as conn:
        # Ensure delivered history is persisted before deleting the batch
        record_delivered_leads(conn, batch_id)
        cur = conn.execute("DELETE FROM batches WHERE id = %s", (batch_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Batch not found.")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Step 1: Ingest Apollo CSV
# ---------------------------------------------------------------------------

@app.post("/api/batches/{batch_id}/upload")
async def api_upload_csv(batch_id: int, file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="CSV file is empty.")
    text = decode_csv_bytes(raw_bytes)
    with db_session() as conn:
        try:
            ingest_stats = ingest_apollo_csv(conn, batch_id, text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        batch_stats = get_batch_stats(conn, batch_id)
    return {"ingest": ingest_stats, "stats": batch_stats}


@app.post("/api/batches/{batch_id}/load-sample")
def api_load_sample_csv(batch_id: int) -> dict[str, Any]:
    if not SAMPLE_CSV_PATH.is_file():
        raise HTTPException(status_code=404, detail="sample_apollo.csv not found.")
    text = SAMPLE_CSV_PATH.read_text(encoding="utf-8-sig")
    with db_session() as conn:
        try:
            ingest_stats = ingest_apollo_csv(conn, batch_id, text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        batch_stats = get_batch_stats(conn, batch_id)
    return {"ingest": ingest_stats, "stats": batch_stats}


# ---------------------------------------------------------------------------
# Async Pipeline Steps & SSE
# ---------------------------------------------------------------------------

@app.post("/api/batches/{batch_id}/run/{step}")
async def api_run_step(batch_id: int, step: str) -> dict[str, Any]:
    with db_session() as conn:
        exists = conn.execute("SELECT id FROM batches WHERE id = %s", (batch_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="Batch not found.")

    step_map = {
        "domains": run_check_domains,
        "icp_sample": lambda ctx: run_icp_classification(ctx, mode="sample", sample_size=25),
        "icp_all": lambda ctx: run_icp_classification(ctx, mode="all"),
        "verify_emails": run_verify_emails,
        "allocate_signals": run_allocate_and_signals,
    }
    if step not in step_map:
        raise HTTPException(status_code=400, detail=f"Invalid step: {step}")

    try:
        job = job_manager.start(batch_id, step, step_map[step])
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return job


@app.post("/api/batches/{batch_id}/cancel")
def api_cancel_job(batch_id: int) -> dict[str, bool]:
    return {"cancelled": job_manager.cancel(batch_id)}


@app.get("/api/batches/{batch_id}/jobs")
def api_list_jobs(batch_id: int) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE batch_id = %s ORDER BY id DESC LIMIT 20", (batch_id,)
        ).fetchall()
        return [serialize_job(r) for r in rows]


@app.get("/api/batches/{batch_id}/events")
async def api_batch_events(batch_id: int) -> StreamingResponse:
    q = job_manager.subscribe(batch_id)

    async def _gen() -> AsyncIterator[str]:
        try:
            with db_session() as conn:
                stats = get_batch_stats(conn, batch_id)
                latest = conn.execute(
                    "SELECT * FROM jobs WHERE batch_id = %s ORDER BY id DESC LIMIT 1", (batch_id,)
                ).fetchone()
            init_payload = {
                "type": "snapshot",
                "batch_id": batch_id,
                "is_running": job_manager.is_running(batch_id),
                "stats": stats,
                "latest_job": serialize_job(latest) if latest else None,
            }
            yield f"data: {json.dumps(init_payload, ensure_ascii=False)}\n\n"

            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            job_manager.unsubscribe(batch_id, q)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Companies & ICP Review
# ---------------------------------------------------------------------------

@app.get("/api/batches/{batch_id}/companies")
def api_list_companies(
    batch_id: int,
    domain_status: str = Query(default=""),
    icp_status: str = Query(default=""),
    sample_only: bool = Query(default=False),
    q: str = Query(default=""),
) -> list[dict[str, Any]]:
    clauses = ["c.batch_id = %s"]
    params: list[Any] = [batch_id]

    if domain_status:
        if domain_status == "dead_or_parked":
            clauses.append("c.domain_status IN ('dead', 'parked')")
        else:
            clauses.append("c.domain_status = %s")
            params.append(domain_status)
    if icp_status:
        if icp_status == "approved_any":
            clauses.append("c.icp_status IN ('approved', 'manual_approved')")
        elif icp_status == "rejected_any":
            clauses.append("c.icp_status IN ('rejected', 'manual_rejected')")
        else:
            clauses.append("c.icp_status = %s")
            params.append(icp_status)
    if sample_only:
        clauses.append("c.sample_selected = TRUE")
    if q.strip():
        like = f"%{q.strip().lower()}%"
        clauses.append("(LOWER(c.domain) LIKE %s OR LOWER(c.clean_company_name) LIKE %s OR LOWER(c.industry) LIKE %s)")
        params.extend([like, like, like])

    sql = f"""
        SELECT c.*,
               (SELECT COUNT(*) FROM leads l WHERE l.company_id = c.id AND l.dedup_status = 'active') AS lead_count
        FROM batch_companies c
        WHERE {' AND '.join(clauses)}
        ORDER BY c.sample_selected DESC, COALESCE(c.icp_score, 0) DESC, c.id ASC
    """
    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [serialize_company(r) for r in rows]


@app.patch("/api/companies/{company_id}")
def api_patch_company(company_id: int, body: CompanyPatch) -> dict[str, Any]:
    allowed = {"pending", "approved", "rejected", "manual_approved", "manual_rejected"}
    with db_session() as conn:
        row = conn.execute("SELECT * FROM batch_companies WHERE id = %s", (company_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Company not found.")

        now = utc_now()
        new_status = body.icp_status if body.icp_status is not None else row["icp_status"]
        if new_status not in allowed:
            raise HTTPException(status_code=400, detail="Invalid icp_status.")
        new_reason = body.icp_reason if body.icp_reason is not None else row["icp_reason"]
        new_summary = body.business_summary if body.business_summary is not None else row["business_summary"]
        new_hook = body.website_hook if body.website_hook is not None else row.get("website_hook", "")

        conn.execute(
            """
            UPDATE batch_companies
            SET icp_status = %s, icp_reason = %s, business_summary = %s,
                website_hook = %s, updated_at = %s
            WHERE id = %s
            """,
            (new_status, new_reason, new_summary, new_hook, now, company_id),
        )

        if new_status in ("rejected", "manual_rejected"):
            conn.execute(
                """
                UPDATE leads SET delivery_status = 'excluded_icp', updated_at = %s
                WHERE company_id = %s AND dedup_status = 'active'
                  AND delivery_status IN ('candidate', 'reserve')
                """,
                (now, company_id),
            )
        elif new_status in ("approved", "manual_approved"):
            conn.execute(
                """
                UPDATE leads SET delivery_status = 'candidate', updated_at = %s
                WHERE company_id = %s AND dedup_status = 'active'
                  AND delivery_status = 'excluded_icp'
                """,
                (now, company_id),
            )

        updated = conn.execute("SELECT * FROM batch_companies WHERE id = %s", (company_id,)).fetchone()
        return {
            **serialize_company(updated),
            "stats": get_batch_stats(conn, int(updated["batch_id"])),
        }


# ---------------------------------------------------------------------------
# Leads Table, Concrete Signals Picker & Inline Edit
# ---------------------------------------------------------------------------

@app.get("/api/batches/{batch_id}/leads")
def api_list_leads(
    batch_id: int,
    delivery_status: str = Query(default=""),
    email_status: str = Query(default=""),
    q: str = Query(default=""),
    limit: int = Query(default=500, ge=1, le=5000),
) -> list[dict[str, Any]]:
    clauses = ["l.batch_id = %s"]
    params: list[Any] = [batch_id]

    if delivery_status:
        if delivery_status == "excluded":
            clauses.append("l.delivery_status LIKE 'excluded_%%'")
        else:
            clauses.append("l.delivery_status = %s")
            params.append(delivery_status)
    if email_status:
        clauses.append("l.email_status = %s")
        params.append(email_status)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        clauses.append(
            "(LOWER(l.clean_full_name) LIKE %s OR LOWER(l.email) LIKE %s OR LOWER(l.clean_company) LIKE %s OR LOWER(l.domain) LIKE %s OR LOWER(l.buying_signal) LIKE %s)"
        )
        params.extend([like, like, like, like, like])

    sql = f"""
        SELECT l.*, COALESCE(c.icp_score, 0) AS icp_score,
               COALESCE(c.business_summary, '') AS business_summary
        FROM leads l
        LEFT JOIN batch_companies c ON c.id = l.company_id
        WHERE {' AND '.join(clauses)}
        ORDER BY
            CASE l.delivery_status
                WHEN 'delivered' THEN 0
                WHEN 'reserve' THEN 1
                WHEN 'candidate' THEN 2
                WHEN 'bounced' THEN 3
                ELSE 4
            END,
            icp_score DESC,
            l.seniority_rank ASC,
            l.id ASC
        LIMIT %s
    """
    params.append(limit)
    with db_session() as conn:
        batch = conn.execute(
            "SELECT client_id, signal_language FROM batches WHERE id = %s", (batch_id,)
        ).fetchone()
        sig_lang = (batch["signal_language"] if batch else "en") or "en"
        client_kw = ""
        if batch and batch["client_id"] is not None:
            c_row = conn.execute(
                "SELECT signal_keywords FROM clients WHERE id = %s", (batch["client_id"],)
            ).fetchone()
            if c_row:
                client_kw = str(c_row["signal_keywords"] or "")

        companies_map = {
            int(c["id"]): dict(c)
            for c in conn.execute(
                "SELECT * FROM batch_companies WHERE batch_id = %s", (batch_id,)
            ).fetchall()
        }
        rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            item = serialize_lead(r)
            comp = companies_map.get(int(r["company_id"])) if r["company_id"] else None
            item["available_signals"] = build_signal_candidates_for_lead(
                dict(r), comp, signal_language=sig_lang, client_keywords=client_kw
            )
            out.append(item)
        return out


@app.patch("/api/leads/{lead_id}")
def api_patch_lead(lead_id: int, body: LeadPatch) -> dict[str, Any]:
    allowed_delivery = {
        "candidate", "delivered", "reserve", "bounced",
        "excluded_icp", "excluded_email", "excluded_client_history",
    }
    with db_session() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = %s", (lead_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Lead not found.")

        now = utc_now()
        fields: dict[str, Any] = {"updated_at": now}
        if body.buying_signal is not None:
            fields["buying_signal"] = body.buying_signal.strip()
            fields["signal_manual"] = True
        if body.signal_source is not None:
            fields["signal_source"] = body.signal_source.strip()
        if body.signal_category is not None:
            fields["signal_category"] = body.signal_category.strip()
        if body.signal_url is not None:
            fields["signal_url"] = body.signal_url.strip()
        if body.delivery_status is not None:
            if body.delivery_status not in allowed_delivery:
                raise HTTPException(status_code=400, detail="Invalid delivery_status.")
            fields["delivery_status"] = body.delivery_status
            if body.delivery_status == "delivered" and not row.get("delivered_at"):
                fields["delivered_at"] = now

        set_clause = ", ".join(f"{k} = %s" for k in fields)
        conn.execute(f"UPDATE leads SET {set_clause} WHERE id = %s", [*fields.values(), lead_id])

        if body.delivery_status == "delivered":
            record_delivered_leads(conn, int(row["batch_id"]), [lead_id])

        updated = conn.execute("SELECT * FROM leads WHERE id = %s", (lead_id,)).fetchone()
        return {
            **serialize_lead(updated),
            "stats": get_batch_stats(conn, int(updated["batch_id"])),
        }


# ---------------------------------------------------------------------------
# Exports (CSV, Google Sheets, Webhook JSON)
# ---------------------------------------------------------------------------

@app.get("/api/batches/{batch_id}/export/csv")
def api_export_csv(batch_id: int, scope: str = Query(default="delivered")) -> Response:
    if scope not in ("delivered", "reserve", "replacements", "all_valid", "qa_summary", "rejected_audit"):
        raise HTTPException(status_code=400, detail="Invalid scope.")
    with db_session() as conn:
        batch = conn.execute("SELECT name FROM batches WHERE id = %s", (batch_id,)).fetchone()
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found.")
        if scope == "qa_summary":
            csv_text = build_qa_summary_csv(conn, batch_id)
        elif scope == "rejected_audit":
            csv_text, _ = build_rejected_audit_csv(conn, batch_id)
        else:
            csv_text = build_csv(conn, batch_id, scope=scope)
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in batch["name"]).strip("_") or f"batch_{batch_id}"
    filename = f"datazo_{safe_name}_{scope}.csv"
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/batches/{batch_id}/export/qa-text")
def api_export_qa_text(batch_id: int) -> dict[str, Any]:
    with db_session() as conn:
        try:
            _, summary_text = build_qa_summary_rows(conn, batch_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"summary_text": summary_text}


@app.post("/api/batches/{batch_id}/export/save-pack")
def api_save_delivery_pack(batch_id: int) -> dict[str, Any]:
    with db_session() as conn:
        try:
            return save_delivery_pack_to_output(conn, batch_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/batches/{batch_id}/export/save-csv")
def api_save_csv_output(batch_id: int, scope: str = Query(default="delivered")) -> dict[str, Any]:
    if scope not in ("delivered", "reserve", "replacements", "all_valid", "qa_summary", "rejected_audit"):
        raise HTTPException(status_code=400, detail="Invalid scope.")
    with db_session() as conn:
        try:
            return save_csv_to_output(conn, batch_id, scope=scope)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/batches/{batch_id}/export/sheets")
def api_export_sheets(batch_id: int, body: SheetsExportRequest) -> dict[str, Any]:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        try:
            return export_to_google_sheets(conn, batch_id, body.sheet_url, dry_run=dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/batches/{batch_id}/export/webhook")
async def api_export_webhook(batch_id: int, body: WebhookExportRequest) -> dict[str, Any]:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        try:
            return await export_to_webhook(
                conn, batch_id, body.webhook_url, body.field_mapping, dry_run=dry_run
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Step 6: Bounce Replacements
# ---------------------------------------------------------------------------

@app.get("/api/batches/{batch_id}/replacements")
def api_list_replacements(batch_id: int) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM replacement_events WHERE batch_id = %s ORDER BY id DESC LIMIT 200",
            (batch_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["synced_to_sheets"] = bool(d.get("synced_to_sheets"))
            d["created_at"] = to_iso(d.get("created_at"))
            out.append(d)
        return out


@app.post("/api/batches/{batch_id}/replace/preview")
def api_replace_preview(batch_id: int, body: ReplaceRequest) -> dict[str, Any]:
    emails = parse_bounced_emails(body.raw_text)
    if not emails:
        raise HTTPException(status_code=400, detail="No valid email addresses found in the text provided.")
    with db_session() as conn:
        try:
            return preview_replacements(conn, batch_id, emails)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/batches/{batch_id}/replace/commit")
def api_replace_commit(batch_id: int, body: ReplaceRequest) -> dict[str, Any]:
    emails = parse_bounced_emails(body.raw_text)
    if not emails:
        raise HTTPException(status_code=400, detail="No valid email addresses found in the text provided.")
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        try:
            res = commit_replacements(
                conn, batch_id, emails, sync_sheets=body.sync_sheets, dry_run=dry_run
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        res["stats"] = get_batch_stats(conn, batch_id)
        return res
