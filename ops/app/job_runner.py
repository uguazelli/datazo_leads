from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

from app.db import db_session, get_batch_stats, serialize_job, utc_now_iso

logger = logging.getLogger(__name__)


class JobContext:
    """Passed into each pipeline step runner to emit progress and logs."""

    def __init__(self, manager: JobManager, batch_id: int, job_id: int, step: str) -> None:
        self.manager = manager
        self.batch_id = batch_id
        self.job_id = job_id
        self.step = step
        self.total = 0
        self.processed = 0
        self.succeeded = 0
        self.failed_count = 0
        self.logs: list[str] = []
        self._cancel_event = asyncio.Event()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    async def set_total(self, total: int, message: str = "") -> None:
        self.total = total
        if message:
            self._append_log(message)
        self._persist("running")
        await self._broadcast("progress")

    async def advance(
        self,
        succeeded: bool = True,
        message: str = "",
        delta: int = 1,
    ) -> None:
        self.processed += delta
        if succeeded:
            self.succeeded += delta
        else:
            self.failed_count += delta
        if message:
            self._append_log(message)
        self._persist("running")
        await self._broadcast("progress")

    async def log(self, message: str) -> None:
        self._append_log(message)
        self._persist("running")
        await self._broadcast("log")

    def _append_log(self, message: str) -> None:
        stamp = utc_now_iso().split("T")[1].rstrip("Z")[:8]
        self.logs.append(f"[{stamp}] {message}")
        if len(self.logs) > 200:
            self.logs = self.logs[-200:]

    def _persist(self, status: str, error_message: str = "", finished: bool = False) -> None:
        finished_at = utc_now_iso() if finished else None
        with db_session() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, total = ?, processed = ?, succeeded = ?, failed_count = ?,
                    log_lines_json = ?, error_message = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    self.total,
                    self.processed,
                    self.succeeded,
                    self.failed_count,
                    json.dumps(self.logs, ensure_ascii=False),
                    error_message,
                    finished_at,
                    self.job_id,
                ),
            )

    async def _broadcast(self, event_type: str, status: str = "running", error: str = "") -> None:
        with db_session() as conn:
            stats = get_batch_stats(conn, self.batch_id)
        payload = {
            "type": event_type,
            "job_id": self.job_id,
            "batch_id": self.batch_id,
            "step": self.step,
            "status": status,
            "total": self.total,
            "processed": self.processed,
            "succeeded": self.succeeded,
            "failed_count": self.failed_count,
            "logs": self.logs[-30:],
            "error_message": error,
            "stats": stats,
        }
        await self.manager.publish(self.batch_id, payload)


StepCoroutine = Callable[[JobContext], Awaitable[None]]


class JobManager:
    def __init__(self) -> None:
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._contexts: dict[int, JobContext] = {}
        self._subscribers: dict[int, list[asyncio.Queue[dict[str, Any]]]] = {}

    def is_running(self, batch_id: int) -> bool:
        task = self._tasks.get(batch_id)
        return task is not None and not task.done()

    def get_active_job_id(self, batch_id: int) -> int | None:
        if not self.is_running(batch_id):
            return None
        ctx = self._contexts.get(batch_id)
        return ctx.job_id if ctx else None

    def subscribe(self, batch_id: int) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(batch_id, []).append(q)
        return q

    def unsubscribe(self, batch_id: int, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(batch_id)
        if not subs:
            return
        if q in subs:
            subs.remove(q)
        if not subs:
            self._subscribers.pop(batch_id, None)

    async def publish(self, batch_id: int, event: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(batch_id, [])):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def start(self, batch_id: int, step: str, coro_factory: StepCoroutine) -> dict[str, Any]:
        if self.is_running(batch_id):
            raise RuntimeError("Já existe uma etapa em execução neste pedido.")

        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO jobs (batch_id, step, status, started_at)
                VALUES (?, ?, 'running', ?)
                """,
                (batch_id, step, utc_now_iso()),
            )
            job_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE batches SET status = ?, updated_at = ? WHERE id = ?",
                (f"running_{step}", utc_now_iso(), batch_id),
            )
            job_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

        ctx = JobContext(self, batch_id, job_id, step)
        self._contexts[batch_id] = ctx

        async def _runner() -> None:
            try:
                await ctx._broadcast("started", status="running")
                await coro_factory(ctx)
                if ctx.is_cancelled:
                    ctx._persist("cancelled", finished=True)
                    with db_session() as conn:
                        conn.execute(
                            "UPDATE batches SET status = 'cancelled', updated_at = ? WHERE id = ?",
                            (utc_now_iso(), batch_id),
                        )
                    await ctx._broadcast("finished", status="cancelled")
                else:
                    ctx._persist("completed", finished=True)
                    with db_session() as conn:
                        conn.execute(
                            "UPDATE batches SET status = ?, updated_at = ? WHERE id = ?",
                            (f"done_{step}", utc_now_iso(), batch_id),
                        )
                    await ctx._broadcast("finished", status="completed")
            except asyncio.CancelledError:
                ctx._append_log("Execução cancelada pelo usuário.")
                ctx._persist("cancelled", finished=True)
                with db_session() as conn:
                    conn.execute(
                        "UPDATE batches SET status = 'cancelled', updated_at = ? WHERE id = ?",
                        (utc_now_iso(), batch_id),
                    )
                await ctx._broadcast("finished", status="cancelled")
            except Exception as exc:
                logger.exception("Job %s (step=%s) failed", job_id, step)
                err = str(exc)
                ctx._append_log(f"ERRO: {err}")
                ctx._persist("failed", error_message=err, finished=True)
                with db_session() as conn:
                    conn.execute(
                        "UPDATE batches SET status = 'error', updated_at = ? WHERE id = ?",
                        (utc_now_iso(), batch_id),
                    )
                await ctx._broadcast("finished", status="failed", error=err)
            finally:
                self._tasks.pop(batch_id, None)
                self._contexts.pop(batch_id, None)

        task = asyncio.create_task(_runner())
        self._tasks[batch_id] = task
        return serialize_job(job_row)

    def cancel(self, batch_id: int) -> bool:
        ctx = self._contexts.get(batch_id)
        if ctx is None:
            return False
        ctx.request_cancel()
        return True


job_manager = JobManager()
