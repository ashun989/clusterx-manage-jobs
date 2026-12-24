"""Infer dispatch constraints separately from resource headroom, per snapshot."""

from typing import Literal

from pydantic import BaseModel

from .clusterx import _parse_time

RANK = {"NORMAL": 1, "HIGH": 2, "HIGHEST": 3}


class PolicyWait(BaseModel):
    source: Literal["inferred"]
    reason: Literal["higher_priority", "fifo"]
    blocker_id: str | None
    strategy: Literal["BALANCED", "STRONG_PRIORITY"]


class Scheduling(BaseModel):
    strategy: str | None
    status: Literal["available", "unknown_strategy", "incomplete", "unknown_priority"]
    blocker_ids: list[str]
    blocked_tasks: int
    blocked_gpu: int


def dequeue_strategy(props):
    settings = props.get("advanced_settings")
    value = settings.get("dequeue_strategy") if isinstance(settings, dict) else None
    if isinstance(value, str):
        return value.strip().upper() or None
    return None


def diagnose(snap):
    strategy = snap.get("dequeue_strategy")
    summary = dict(
        strategy=strategy,
        status="available",
        blocker_ids=[],
        blocked_tasks=0,
        blocked_gpu=0,
    )
    snap["scheduling"] = summary
    jobs = [
        t
        for t in snap["pending_workloads"]
        if not t.get("cpu_spot")
        and t.get("queue_key") == "elastic"
        and (t.get("waiting_gpu") or 0) > 0
    ]
    if strategy not in ("BALANCED", "STRONG_PRIORITY", "HIGH_UTILIZATION"):
        summary["status"] = "unknown_strategy"
        return
    if not snap["pending_complete"]:
        summary["status"] = "incomplete"
        return
    if strategy == "HIGH_UTILIZATION" or not jobs:
        return
    if any(t.get("priority") not in RANK for t in jobs):
        summary["status"] = "unknown_priority"
        return

    rank = max(RANK[t["priority"]] for t in jobs)
    leaders = [t for t in jobs if RANK[t["priority"]] == rank]
    # Under BALANCED there is no observable order within the highest tier.
    # Under strict FIFO a tie at the earliest submission is not a known order.
    fifo = strategy == "STRONG_PRIORITY"
    if fifo:
        times = [_parse_time(t.get("create_time")) for t in leaders]
        if all(times):
            first = min(times)
            leaders = [t for t, ts in zip(leaders, times) if ts == first]
    ids = sorted(t["workload_id"] for t in leaders)
    head = set(ids)
    for task in jobs:
        if task["workload_id"] in head:
            continue
        task["policy_wait"] = dict(
            source="inferred",
            reason="higher_priority" if RANK[task["priority"]] < rank else "fifo",
            strategy=strategy,
            blocker_id=ids[0] if len(ids) == 1 else None,
        )
        summary["blocked_tasks"] += 1
        summary["blocked_gpu"] += task["waiting_gpu"]
    if summary["blocked_tasks"]:
        summary["blocker_ids"] = ids
