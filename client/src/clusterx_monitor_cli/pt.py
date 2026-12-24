"""Pure projections of PT dashboard data. No Clusterx SDK or credentials."""

from __future__ import annotations

from datetime import datetime
import time

KINDS = {"training": "trainingJob", "inference": "air", "dev": "aid"}
PENDING = {"WAITING", "PARTIAL"}
REASONS = {
    "queue": "队列配额不足",
    "pool": "共享池未分配卡不足",
    "both": "队列配额与共享池余量均不足",
    "fragmented": "满足单节点卡数的物理节点不足",
    "host_resources": "物理节点剩余 CPU 或内存不足",
    "no_shortfall": "未观察到资源缺口，调度原因未知",
    "unknown": "采样过期或信息不足，原因未知",
    "inactive": "当前没有待分配的资源请求",
}


def prepare(board):
    if not isinstance(board, dict) or not {"elastic", "spot"} <= set(
        board.get("queues") or {}
    ):
        raise ValueError("需要 PT Monitor v6 双队列接口")
    try:
        age = (
            time.time()
            - datetime.fromisoformat(
                board["generated_at"].replace("Z", "+00:00")
            ).timestamp()
        )
        stale = age < -60 or age > 2 * float(board["interval_s"])
    except (ValueError, TypeError, KeyError, AttributeError):
        age, stale = None, True
    freshness = board.get("freshness") or {}
    board["freshness"] = {
        **freshness,
        "age_seconds": age,
        "stale": stale or bool(freshness.get("stale")),
    }
    return board


def metadata(board):
    return {
        k: board[k]
        for k in ("snapshot_id", "generated_at", "freshness", "warnings")
        if k in board
    }


def groups(board):
    for g in board["groups"]:
        target = g.get("gpu_quota")
        delta = None if target is None else target - g["allocated_gpu"]
        yield {
            **g,
            "remaining_gpu": None if delta is None else max(0, delta),
            "over_gpu": None if delta is None else max(0, -delta),
        }


def group_for(board, name):
    return next((g for g in groups(board) if g["group"] == name), None)


def overview(board):
    total = board["capacity"]["total_gpu"]
    targets = [
        g.get("gpu_quota") for g in board["groups"] if g["group"] != "unattributed"
    ]
    assigned = sum(v for v in targets if v is not None)
    return {
        **metadata(board),
        "queues": board["queues"],
        "scheduling": board.get("scheduling"),
        "capacity": board["capacity"],
        "group_targets": {
            "sum_gpu": assigned,
            "queue_gpu": total,
            "difference_gpu": total - assigned,
            "unlimited_groups": targets.count(None),
        },
        "telemetry": board.get("telemetry"),
        "alerts": board.get("alerts", []),
    }


def alerts(board, user=None, group=None):
    members = {u["user"]: u["group"] for u in board["users"]}
    tasks = {t["workload_id"]: t for t in board["tasks"]}
    rows = []
    for a in board["alerts"]:
        subject = a["subject"]
        if event := a.get("sharing"):
            if board.get("freshness", {}).get("stale"):
                continue
            involved = set(event["excess_groups"]) | {
                d["group"] for d in event["demand"]
            }
            if user and members.get(user) not in involved:
                continue
            if group and (
                group not in involved or (user and members.get(user) != group)
            ):
                continue
            rows.append(a)
            continue
        if a["subject_type"] == "group":
            if user and members.get(user) != subject:
                continue
            row = {**a, "group": subject}
        else:
            t = tasks.get(subject, {})
            if user and t.get("user") != user:
                continue
            row = {
                **a,
                **{
                    k: t[k]
                    for k in (
                        "user",
                        "group",
                        "workload_id",
                        "workload_name",
                        "queue_key",
                        "type",
                    )
                    if k in t
                },
            }
        if not group or row.get("group") == group:
            rows.append(row)
    return rows


def diagnosis(board, task):
    queue = board["queues"][task["queue_key"]]
    check = task.get("wait_check") or {}
    state = "unknown"
    policy = None
    if not board["freshness"]["stale"] and queue["complete"]:
        state = (
            check.get("state", "unknown") if task["stage"] in PENDING else "inactive"
        )
        if task["stage"] in PENDING and task["queue_key"] == "elastic":
            policy = task.get("policy_wait")
    reason = REASONS.get(state, REASONS["unknown"])
    if policy:
        label = "同级先到先得" if policy["reason"] == "fifo" else "高优先级阻塞"
        reason = f"{label}（策略推断）"
        if state not in {"unknown", "no_shortfall"}:
            reason += " · " + REASONS[state]
    return {
        **metadata(board),
        "task": task,
        "policy_wait": policy,
        "scheduling": board.get("scheduling")
        if task["queue_key"] == "elastic"
        else None,
        "queue": queue,
        "pool": board["capacity"].get("pool")
        if task["queue_key"] == "elastic"
        else None,
        "group": group_for(board, task["group"]),
        "state": state,
        "reason": reason,
        "comparisons": check.get("comparisons", [])
        if state not in {"unknown", "inactive"}
        else [],
    }


def resolve_task(board, identifier):
    for keys in (("workload_id", "workload_uid"), ("resource_name", "workload_name")):
        found = [t for t in board["tasks"] if any(t.get(k) == identifier for k in keys)]
        if len(found) == 1:
            return found[0]
        if found:
            raise ValueError("任务名称重复，请传入唯一的任务 ID")
    raise ValueError(
        "当前快照未找到该任务，请用 tasks 核对 ID 或用 Clusterx 查询已结束任务"
    )


def member(board, user):
    row = next((u for u in board["users"] if u["user"] == user), None)
    if not row:
        raise ValueError("当前成员列表中没有此账号，请核对 --user 或 CLUSTERX_USER")
    return {
        **metadata(board),
        "member": row,
        "group": group_for(board, row["group"]),
        "tasks": [t for t in board["tasks"] if t["user"] == user],
        "alerts": alerts(board, user),
    }


def estimate(board, user, nodes, gpu, cpu, memory):
    """Compare the full request against the same observation, without predicting admission."""
    q = board["queues"]["elastic"]
    total = gpu * nodes
    result = {
        "nodes": nodes,
        "gpu": total,
        "cpu": cpu * nodes,
        "memory_gib": memory * nodes,
    }
    if board["freshness"]["stale"] or not q["complete"]:
        return {**result, "advisory": "采样过期或任务归属不完整，无法估算可用资源"}
    pool = board["capacity"].get("pool") or {}
    left = [
        ("queue_gpu", total, (q["gpu"] or {}).get("remaining")),
        ("cpu", cpu * nodes, (q["cpu"] or {}).get("remaining")),
        ("memory_gib", memory * nodes, (q["memory"] or {}).get("remaining")),
    ]
    if gpu:
        left.append(("pool_gpu", total, pool.get("remaining_gpu")))
        tier = next(
            (
                t
                for t in (board.get("planning") or {}).get("tiers", [])
                if (t["gpu"], t["cpu"], t["memory_gib"]) == (gpu, cpu, memory)
            ),
            None,
        )
        if tier:
            left.append(("matching_nodes", nodes, tier["pool_nodes"]))
            result["capacity_nodes"] = tier["fits"]
            result["constraints"] = tier["limits"]
        elif gpu == pool.get("gpu_per_node"):
            left.append(("whole_nodes", nodes, pool.get("whole_nodes")))
    result["shortfalls"] = {
        k: None if remaining is None else max(0, need - remaining)
        for k, need, remaining in left
    }
    if any(result["shortfalls"].values()):
        result["advisory"] = "当前有资源缺口，可能排队"
    elif None in result["shortfalls"].values():
        result["advisory"] = "部分余量未知，无法判断是否需要排队"
    else:
        result["advisory"] = "未观察到资源缺口，实际分配取决于调度"
    if user:
        owner = next((u for u in board["users"] if u["user"] == user), None)
        group = group_for(board, owner["group"]) if owner else None
        if group:
            after = group["allocated_gpu"] + total
            quota = group.get("gpu_quota")
            result.update(
                group=group["group"],
                projected_gpu=after,
                gpu_quota=quota,
                shared_gpu=max(0, after - quota) if quota is not None else None,
            )
        else:
            result["group_status"] = "账号不在当前成员列表中，无法估算组内配额"
    return result
