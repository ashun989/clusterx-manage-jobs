"""Projection of one queue snapshot for the interactive board."""

from __future__ import annotations
import asyncio
from contextlib import closing
import time
from typing import Literal

from fastapi import APIRouter, Request, Response, HTTPException, Query
from pydantic import BaseModel
from .usage import Report, Scope, report
from .capacity import Pool, WaitCheck


class Meter(BaseModel):
    gpu_compute_util_avg_pct: float | None = None
    gpu_memory_util_avg_pct: float | None = None
    gpu_power_avg_w: float | None = None
    gpu_power_total_w: float | None = None
    reported_gpu_count: int = 0
    compute_reported_gpu_count: int = 0


class Member(BaseModel):
    group: str
    user: str
    allocated_gpu: int
    waiting_gpu: int
    workload_count: int
    telemetry: Meter


class Group(BaseModel):
    group: str
    members: list[str]
    allocated_gpu: int
    waiting_gpu: int
    gpu_quota: int | None
    status: str
    extra_gpu: int
    coordinate_with: list[str]
    telemetry: Meter


class Capacity(BaseModel):
    total_gpu: int
    allocated_gpu: int
    remaining_gpu: int
    waiting_gpu: int
    attributed_gpu: int
    pool: Pool | None = None
    remaining_cpu: float | None = None
    remaining_memory_gib: float | None = None


class Alert(BaseModel):
    severity: str
    subject: str
    subject_type: str | None = None
    message: str
    code: str | None = None


class Task(BaseModel):
    workload_id: str
    workload_uid: str
    workload_name: str
    resource_name: str
    type: str
    cpu_spot: bool = False
    total_cpu: float | None = None
    total_memory_gib: float | None = None
    user: str
    group: str
    stage: Literal["WAITING", "PARTIAL", "STARTING", "RUNNING", "TERMINATING"]
    total_gpu: int
    requested_gpu: int | None
    waiting_gpu: int | None
    runtime_hours: float | None = None
    queue_age_seconds: float | None = None
    priority: str | None = None
    telemetry: Meter
    nodes: list[str]
    issues: list[str]
    resource_violation: bool
    wait_check: WaitCheck | None = None


class Placement(BaseModel):
    pod: str
    node: str
    gpu: int
    phase: str


class Card(BaseModel):
    node: str
    pod: str
    device_index: str | None = None
    gpu_compute_util_pct: float | None = None
    gpu_memory_util_pct: float | None = None
    gpu_power_w: float | None = None


class Event(BaseModel):
    ts: float
    stage: str
    gpu: int
    waiting: int | None


class Detail(Task):
    placements: list[Placement]
    gpus: list[Card]
    events: list[Event]
    console_url: str | None = None
    create_time: str | None = None
    start_time: str | None = None
    runtime_estimated: bool = False
    historical_util: float | None = None
    window_hours: int | None = None


class Dashboard(BaseModel):
    snapshot_id: str
    generated_at: str
    interval_s: int
    queue: str
    capacity: Capacity
    pending_complete: bool
    telemetry: Meter
    users: list[Member]
    groups: list[Group]
    tasks: list[Task]
    alerts: list[Alert]
    warnings: list[str]
    min_wait_minutes: float
    min_jobs: int


def task_fields(row):
    return {
        **row,
        "nodes": sorted({s for p in row["placements"] for s in (p["node"], p["pod"])}),
        "resource_violation": any(
            f["category"] == "resource-shape" and f["status"] == "violation"
            for f in row.get("policy_findings", [])
        ),
        "issues": [
            f["message"]
            for f in row.get("policy_findings", [])
            if f["status"] in ("violation", "warning")
        ],
    }


def encode(snapshot):
    pressure = snapshot["pending_pressure"]
    return (
        Dashboard.model_validate(
            {
                **snapshot,
                "tasks": [
                    task_fields(w)
                    for w in snapshot["pending_workloads"] + snapshot["workloads"]
                ],
                "min_wait_minutes": pressure["min_wait_minutes"],
                "min_jobs": pressure["min_jobs"],
            }
        )
        .model_dump_json()
        .encode()
    )


def router(runtime):
    routes = APIRouter(prefix="/api/v1")
    store = runtime.snapshots
    gate = asyncio.Semaphore(2)
    cache = {}
    pending = {}

    @routes.get("/dashboard", response_model=Dashboard)
    async def dashboard(request: Request):
        meta, body = store.head()
        if body is None:
            raise HTTPException(503, "正在采集首个快照")
        tag = '"' + meta["snapshot_id"] + '"'
        headers = {
            "ETag": tag,
            "Cache-Control": "private, no-cache",
            "X-Monitor-Error": "1" if store.last_error else "0",
        }
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)

    @routes.get("/task/{uid}", response_model=Detail)
    def task(uid: str, snapshot_id: str = Query(max_length=128)):
        row = store.task(snapshot_id, uid)
        if row is None:
            raise HTTPException(404, "该任务已结束或快照已过期，请刷新列表")
        events = []
        if store.persistent_history:
            try:
                with closing(store.persistent_history._connect()) as db:
                    events = [
                        dict(r)
                        for r in db.execute(
                            "SELECT ts,stage,gpu,waiting FROM pt_events WHERE uid=? ORDER BY ts DESC LIMIT 80",
                            (uid,),
                        )
                    ]
            except Exception:
                pass
        history = row.get("historical_telemetry") or {}
        return Detail.model_validate(
            {
                **task_fields(row),
                "events": events,
                "historical_util": history.get("gpu_compute_util_avg_pct"),
                "window_hours": history.get("window_hours"),
            }
        )

    @routes.get("/analytics", response_model=Report)
    async def analytics(
        start: int,
        end: int,
        scope: Scope = "queue",
        name: str = Query("", max_length=256),
    ):
        if (
            not 0 < start < end <= time.time() + 300
            or end - start > 31 * 86400
            or bool(name) != (scope != "queue")
        ):
            raise HTTPException(422, "请选择有效时间范围和对象，最长 31 天")
        history = store.persistent_history
        if not history or time.monotonic() < history._failure_cooldown_until:
            raise HTTPException(503, "历史数据库暂不可用，实时看板仍可使用")
        key = (store.head()[0].get("snapshot_id"), start, end, scope, name)
        if key in cache:
            return cache[key]

        def calculate():
            with closing(history._connect()) as db:
                return report(db, start, end, scope, name)

        async def load():
            try:
                async with gate:
                    result = await asyncio.to_thread(calculate)
                if len(cache) >= 24:
                    cache.pop(next(iter(cache)))
                cache[key] = result
                return result
            finally:
                pending.pop(key, None)

        if key not in pending:
            if len(pending) >= 12:
                raise HTTPException(429, "历史查询较多，请稍后重试")
            pending[key] = asyncio.create_task(load())
        return await asyncio.shield(pending[key])

    return routes
