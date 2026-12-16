"""Elastic soft targets are advisory. Only unmet demand from other groups counts."""

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone

from .queues import breakdown, queue_views, spot_wait
from .capacity import queue_headroom, wait_check
from .rules import (
    _alert,
    _finding,
    _telemetry_summary,
    _workload_limits,
    _set_finding_facets,
)


def _describe_limit(finding):
    observed, limit = finding["observed"], finding["limit"]
    code = finding["code"]
    if code in {"resource.development.cpu_limit", "resource.training.cpu_ratio"}:
        return f"每节点申请 {observed['cpu_per_node']:g} CPU，上限 {limit['max_cpu_per_node']:g} CPU"
    if code in {"resource.development.memory_limit", "resource.training.memory_ratio"}:
        return f"每节点申请 {observed['memory_gib_per_node']:g} GiB 内存，上限 {limit['max_memory_gib_per_node']:g} GiB"
    if code == "resource.development.gpu_limit":
        return f"开发机申请 {observed['gpu']:g} 张 GPU，上限 {limit['max_gpu']:g} 张"
    if code == "runtime.development.one_gpu_limit":
        return f"单卡开发机已运行 {observed['runtime_hours']:g} 小时，上限 {limit['max_runtime_hours']:g} 小时"
    return finding["message"]


def evaluate(raw, policy):
    snap = deepcopy(raw)
    gpu = snap["resources"]["DEVICE"]
    now = datetime.fromisoformat(snap["generated_at"]).astimezone(timezone.utc)
    members = {u: name for name, g in policy.groups.items() for u in g.members}
    members.pop("unknown", None)
    roster = defaultdict(set)
    for user, group in members.items():
        roster[group].add(user)
    targets = {name: g.gpu_quota for name, g in policy.groups.items()}
    explicit = sum(n for n in targets.values() if isinstance(n, int))
    if targets["default"] == "remainder":
        targets["default"] = max(0, gpu["total"] - explicit)
    alerts = []
    if explicit > gpu["total"]:
        snap["warnings"].append(
            f"各组软配额合计 {explicit} 卡，比队列多 {explicit - gpu['total']} 卡。请协调调整目标。"
        )
    complete = snap["pending_complete"]
    threshold = policy.pending_pressure
    rows = snap["workloads"]
    by_user, by_group = defaultdict(list), defaultdict(list)
    waiting, active, eligible = [], [], []

    def metrics(items):
        return _telemetry_summary(items, policy.low_utilization.gpu_power_limit_w)

    dev_count = Counter(
        r["user"] for r in rows if r["type"] == "aid" and r["stage"] == "RUNNING"
    )
    for row in rows:
        user = row["user"]
        group = "unattributed" if user == "unknown" else members.get(user, "default")
        row["group"] = group
        by_group[group].append(row)
        if user != "unknown":
            roster[group].add(user)
        by_user[user].append(row)
        row["telemetry"] = metrics([row])
        row["policy_status"], row["policy_findings"] = "pending", []
        if row["stage"] in ("WAITING", "PARTIAL"):
            waiting.append(row)
            if row.get("cpu_spot"):
                _set_finding_facets(row)
                continue
            if (
                row["queue_age_seconds"] is None
                or row["waiting_gpu"] is None
                or user == "unknown"
            ):
                complete = False
            elif (
                row["waiting_gpu"] > 0
                and row["queue_age_seconds"] >= threshold.min_wait_minutes * 60
            ):
                eligible.append(row)
        else:
            active.append(row)
            if row["stage"] == "RUNNING":
                row["policy_status"], row["policy_findings"] = _workload_limits(
                    row, policy, now
                )
                limit = policy.development.max_instances_per_user
                if (
                    row["type"] == "aid"
                    and user != "unknown"
                    and dev_count[user] > limit
                ):
                    row["policy_status"] = "violation"
                    row["policy_findings"].append(
                        _finding(
                            "resource.development.instances_per_user",
                            "resource-shape",
                            "violation",
                            f"该成员有 {dev_count[user]} 台运行中开发机，上限 {limit} 台",
                            observed={"development_instances": dev_count[user]},
                            limit={"max_instances_per_user": limit},
                        )
                    )
            else:
                row["policy_status"] = row["stage"].lower()
        _set_finding_facets(row)
        for f in row["policy_findings"]:
            if f["status"] == "violation":
                f["message"] = _describe_limit(f)
                alerts.append(
                    _alert(
                        "error",
                        "workload-policy",
                        row["workload_id"],
                        f["message"],
                        code=f["code"],
                        category=f["category"],
                        subject_type="workload",
                        observed=f["observed"],
                        limit=f["limit"],
                    )
                )

    def summary(items):
        return dict(
            allocated_gpu=sum(w["total_gpu"] for w in items),
            waiting_gpu=sum(w["waiting_gpu"] or 0 for w in items),
            workload_count=len(items),
            usage=breakdown(items),
            telemetry=metrics(items),
        )

    def pressure(jobs):
        return dict(
            state="unknown"
            if not complete
            else "active"
            if len(jobs) >= threshold.min_jobs
            else "inactive",
            eligible_jobs=len(jobs),
            min_jobs=threshold.min_jobs,
            min_wait_minutes=threshold.min_wait_minutes,
        )

    groups = []
    for name in sorted(set(targets) | set(by_group)):
        items = by_group[name]
        totals = summary(items)
        target = targets.get(name)
        excess = max(0, totals["allocated_gpu"] - target) if target is not None else 0
        others = [w for w in eligible if w["group"] != name]
        coordinate = excess > 0 and pressure(others)["state"] == "active"
        status = (
            "unknown"
            if not complete or name == "unattributed"
            else "coordinate"
            if coordinate
            else "burst"
            if excess
            else "compliant"
        )
        demand = sorted({w["group"] for w in others}) if coordinate else []
        if coordinate:
            message = f"{name} 组超出软配额 {excess} 卡，{'、'.join(demand)} 组有任务等待资源，请协商共享。"
            alerts.append(
                _alert(
                    "warning",
                    "sharing",
                    name,
                    message,
                    code="sharing.coordinate",
                    category="quota",
                    subject_type="group",
                )
            )
        groups.append(
            dict(
                group=name,
                gpu_quota=target,
                extra_gpu=excess,
                status=status,
                coordinate_with=demand,
                members=sorted(roster[name]),
                pending_pressure=pressure([w for w in eligible if w["group"] == name]),
                **totals,
            )
        )
    snap.update(
        training_tiers=policy.training.tiers(),
        queues=queue_views(snap, policy, complete),
        groups=groups,
        users=[
            dict(
                user=u,
                group="unattributed" if u == "unknown" else members.get(u, "default"),
                **summary(by_user[u]),
            )
            for u in sorted(members.keys() | by_user.keys())
        ],
        alerts=alerts,
        workloads=active,
        pending_workloads=waiting,
        pending_complete=complete,
        pending_pressure=pressure(eligible),
        telemetry=metrics(rows),
        capacity=dict(
            total_gpu=gpu["total"],
            allocated_gpu=gpu["allocated"],
            remaining_gpu=gpu["unallocated"],
            pool=snap.pop("shared_pool", None),
            **queue_headroom(snap["resources"]),
            waiting_gpu=sum(w["waiting_gpu"] or 0 for w in waiting),
            explicit_gpu_quota=explicit,
            attributed_gpu=sum(w["total_gpu"] for w in rows),
        ),
    )
    from .planner import inventory

    snap["planning"] = inventory(snap)
    for row in waiting:
        if row.get("cpu_spot"):
            if snap["queues"]["spot"]["cpu"]:
                row["wait_check"] = spot_wait(row, snap["queues"]["spot"])
            continue
        row["wait_check"] = wait_check(
            row,
            snap["capacity"],
            complete=complete,
            plans=snap["planning"]["tiers"] if row["type"] == "trainingJob" else (),
        )
    snap["telemetry_status"] = (
        "unavailable"
        if not snap["telemetry_available"]
        else "partial"
        if snap["telemetry"]["reported_gpu_count"] < gpu["allocated"]
        else "available"
    )
    return snap
