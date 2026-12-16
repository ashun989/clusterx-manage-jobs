from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Iterable


from .models import PolicyConfig


def _finding(
    code: str,
    category: str,
    status: str,
    message: str,
    *,
    tags: Iterable[str] = (),
    observed: dict[str, Any] | None = None,
    limit: dict[str, Any] | None = None,
    window_hours: int | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "category": category,
        "status": status,
        "message": message,
        "tags": sorted(set(tags)),
        "observed": observed or {},
        "limit": limit or {},
    }
    if window_hours is not None:
        item["window_hours"] = window_hours
    if source_type is not None:
        item["source_type"] = source_type
    if source_id is not None:
        item["source_id"] = source_id
    return item


def _set_finding_facets(row: dict[str, Any]) -> None:
    findings = row.get("policy_findings") or []
    row["finding_categories"] = sorted({str(item["category"]) for item in findings})
    row["finding_codes"] = sorted({str(item["code"]) for item in findings})
    row["finding_tags"] = sorted(
        {str(tag) for item in findings for tag in item.get("tags", [])}
    )


def _status_from_findings(
    findings: Iterable[dict[str, Any]], fallback: str = "compliant"
) -> str:
    statuses = {str(item.get("status")) for item in findings}
    if "violation" in statuses:
        return "violation"
    if "warning" in statuses:
        return "warning"
    if "unknown" in statuses:
        return "unknown"
    return fallback


def _alert(
    severity: str,
    kind: str,
    subject: Any,
    message: str,
    *,
    code: str,
    category: str,
    subject_type: str,
    tags: Iterable[str] = (),
    observed: dict[str, Any] | None = None,
    limit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    alert = {
        "severity": severity,
        "kind": kind,
        "subject": subject,
        "message": message,
        "code": code,
        "category": category,
        "subject_type": subject_type,
        "tags": sorted(set(tags)),
        "finding_categories": [category],
        "finding_codes": [code],
        "finding_tags": sorted(set(tags)),
    }
    if observed is not None:
        alert["observed"] = observed
    if limit is not None:
        alert["limit"] = limit
    return alert


def _sum(values: Iterable[Any]) -> float:
    return sum(float(value or 0) for value in values)


def _clean(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(float(value), 3)


def _optional_sum(values: Iterable[Any]) -> int | float | None:
    items = list(values)
    if any(value is None for value in items):
        return None
    return _clean(_sum(items))


def _telemetry_summary(
    workloads: Iterable[dict[str, Any]], power_limit_w: float
) -> dict[str, Any]:
    cards = [card for workload in workloads for card in workload.get("gpus", [])]
    allocated = int(_sum(workload.get("total_gpu") for workload in workloads))
    reported = [
        card
        for card in cards
        if any(
            card.get(field) is not None
            for field in ("gpu_compute_util_pct", "gpu_memory_util_pct", "gpu_power_w")
        )
    ]
    compute = [
        float(card["gpu_compute_util_pct"])
        for card in cards
        if card.get("gpu_compute_util_pct") is not None
    ]
    memory = [
        float(card["gpu_memory_util_pct"])
        for card in cards
        if card.get("gpu_memory_util_pct") is not None
    ]
    powers = [
        float(card["gpu_power_w"])
        for card in cards
        if card.get("gpu_power_w") is not None
        and math.isfinite(float(card["gpu_power_w"]))
        and float(card["gpu_power_w"]) >= 0
    ]

    def average(items: list[float]) -> float | None:
        return round(sum(items) / len(items), 2) if items else None

    return {
        "allocated_gpu_count": allocated,
        "reported_gpu_count": len(reported),
        "compute_reported_gpu_count": len(compute),
        "memory_reported_gpu_count": len(memory),
        "power_reported_gpu_count": len(powers),
        "gpu_compute_util_avg_pct": average(compute),
        "gpu_memory_util_avg_pct": average(memory),
        "gpu_power_util_avg_pct": sum(powers) / len(powers) / power_limit_w * 100
        if powers
        else None,
        "gpu_power_limit_w": power_limit_w,
        "gpu_power_total_w": round(sum(powers), 2) if powers else None,
        "gpu_power_avg_w": average(powers),
    }


def _runtime_hours(workload: dict[str, Any], now: datetime) -> float | None:
    timestamp = (
        workload.get("runtime_anchor_time")
        or workload.get("start_time")
        or workload.get("create_time")
        or workload.get("resource_create_time")
    )
    if not timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (now - parsed.astimezone(timezone.utc)).total_seconds() / 3600)


def _workload_limits(
    workload: dict[str, Any], policy: PolicyConfig, now: datetime
) -> tuple[str, list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    unknown_resources = False
    kind = str(workload.get("type") or "unknown")
    placements = workload.get("placements") or []
    # The AID instance spec is per instance. CPU-only instances have no GPU
    # telemetry to locate their host. Evaluate the spec without inventing a node.
    if (
        kind == "aid"
        and not placements
        and workload.get("resource_basis") == "requested"
    ):
        placements = [
            dict(
                cpu=workload.get("total_cpu"),
                memory_gib=workload.get("total_memory_gib"),
            )
        ]
    anchor = (
        workload.get("runtime_anchor_time")
        or workload.get("start_time")
        or workload.get("create_time")
        or workload.get("resource_create_time")
    )
    quality = workload.get("runtime_quality")
    source = workload.get("runtime_source")
    if quality not in {"exact", "observed", "estimated", "unavailable"}:
        quality = (
            "exact"
            if workload.get("start_time")
            else "estimated"
            if anchor
            else "unavailable"
        )
    if not source:
        source = (
            "training_status_start"
            if workload.get("start_time")
            else "pod_create_time"
            if workload.get("create_time")
            else "resource_create_time"
            if workload.get("resource_create_time")
            else None
        )
    workload["runtime_anchor_time"] = anchor
    workload["runtime_source"] = source
    workload["runtime_quality"] = quality
    runtime = _runtime_hours(workload, now)
    workload["runtime_hours"] = round(runtime, 2) if runtime is not None else None
    workload["runtime_estimated"] = quality == "estimated"
    if (
        kind in {"aid", "trainingJob"}
        and not placements
        and (
            workload.get("total_cpu") is None
            or workload.get("total_memory_gib") is None
        )
    ):
        unknown_resources = True
        findings.append(
            _finding(
                f"resource.{'development' if kind == 'aid' else 'training'}.placement_unknown",
                "resource-shape",
                "unknown",
                "workload resource placement is unavailable; limits cannot be evaluated",
                tags=(kind, "resource", "unknown"),
            )
        )
    if kind == "aid":
        cfg = policy.development
        total_gpu = float(workload.get("total_gpu") or 0)
        if total_gpu > cfg.max_gpu:
            findings.append(
                _finding(
                    "resource.development.gpu_limit",
                    "resource-shape",
                    "violation",
                    f"development GPU {total_gpu:g} exceeds {cfg.max_gpu}",
                    tags=("development", "gpu"),
                    observed={"gpu": total_gpu},
                    limit={"max_gpu": cfg.max_gpu},
                )
            )
        max_cpu = (
            cfg.zero_gpu_max_cpu_per_node
            if total_gpu == 0
            else cfg.one_gpu_max_cpu_per_node
        )
        max_memory = (
            cfg.zero_gpu_max_memory_gib_per_node
            if total_gpu == 0
            else cfg.one_gpu_max_memory_gib_per_node
        )
        for placement in placements:
            cpu = placement.get("cpu")
            memory = placement.get("memory_gib")
            if cpu is None:
                unknown_resources = True
                findings.append(
                    _finding(
                        "resource.development.cpu_unknown",
                        "resource-shape",
                        "unknown",
                        "development CPU usage is unavailable; limit cannot be evaluated",
                        tags=("development", "cpu", "unknown"),
                    )
                )
            elif float(cpu) > max_cpu:
                findings.append(
                    _finding(
                        "resource.development.cpu_limit",
                        "resource-shape",
                        "violation",
                        "development CPU per node exceeds limit",
                        tags=("development", "cpu"),
                        observed={"cpu_per_node": float(cpu)},
                        limit={"max_cpu_per_node": max_cpu},
                    )
                )
            if memory is None:
                unknown_resources = True
                findings.append(
                    _finding(
                        "resource.development.memory_unknown",
                        "resource-shape",
                        "unknown",
                        "development memory usage is unavailable; limit cannot be evaluated",
                        tags=("development", "memory", "unknown"),
                    )
                )
            elif float(memory) > max_memory:
                findings.append(
                    _finding(
                        "resource.development.memory_limit",
                        "resource-shape",
                        "violation",
                        "development memory per node exceeds limit",
                        tags=("development", "memory"),
                        observed={"memory_gib_per_node": float(memory)},
                        limit={"max_memory_gib_per_node": max_memory},
                    )
                )
        if (
            total_gpu == 1
            and runtime is not None
            and runtime > cfg.one_gpu_max_runtime_hours
        ):
            findings.append(
                _finding(
                    "runtime.development.one_gpu_limit",
                    "runtime",
                    "violation",
                    "one-GPU development runtime exceeds limit",
                    tags=("development", "gpu", "runtime"),
                    observed={
                        "runtime_hours": round(runtime, 2),
                        "runtime_quality": quality,
                        "runtime_source": source,
                    },
                    limit={"max_runtime_hours": cfg.one_gpu_max_runtime_hours},
                )
            )
    elif kind == "trainingJob":
        cfg = policy.training
        requests = workload.get("training_requests")
        for placement in requests or placements:
            if placement.get("gpu") is None:
                unknown_resources = True
                continue
            gpus = float(placement.get("gpu") or 0)
            cpu = placement.get("cpu")
            memory = placement.get("memory_gib")
            machines = placement.get("machine_types")
            if requests and gpus > 0 and (not machines or cfg.machine_type in machines):
                allowed = cfg.gpu_counts_per_node
                expected_cpu = gpus * cfg.cpu_per_gpu
                expected_memory = gpus * cfg.memory_gib_per_gpu
                if (
                    gpus not in allowed
                    or (cpu is not None and cpu != expected_cpu)
                    or (memory is not None and memory != expected_memory)
                ):
                    hint = (
                        f"每节点 {gpus:g} 卡须申请 {expected_cpu:g} 核、{expected_memory:g} GiB"
                        if gpus in allowed
                        else "每节点可选卡数为 " + "、".join(map(str, allowed))
                    )
                    findings.append(
                        _finding(
                            "resource.training.tier",
                            "resource-shape",
                            "violation",
                            f"训练规格不匹配，{hint}",
                            tags=("training", "gpu-tier"),
                            observed=dict(gpu=gpus, cpu=cpu, memory_gib=memory),
                            limit={"tiers": cfg.tiers()},
                        )
                    )
                    continue
            max_cpu = (
                cfg.zero_gpu_max_cpu_per_node if gpus == 0 else gpus * cfg.cpu_per_gpu
            )
            max_memory = (
                cfg.zero_gpu_max_memory_gib_per_node
                if gpus == 0
                else gpus * cfg.memory_gib_per_gpu
            )
            if cpu is None:
                unknown_resources = True
                findings.append(
                    _finding(
                        "resource.training.cpu_unknown",
                        "resource-shape",
                        "unknown",
                        "training CPU usage is unavailable; limit cannot be evaluated",
                        tags=("training", "cpu", "unknown"),
                    )
                )
            elif float(cpu) > max_cpu:
                findings.append(
                    _finding(
                        "resource.training.cpu_ratio",
                        "resource-shape",
                        "violation",
                        "training CPU per node exceeds resource ratio",
                        tags=("training", "cpu", "gpu-ratio"),
                        observed={"cpu_per_node": float(cpu), "gpu_per_node": gpus},
                        limit={"max_cpu_per_node": max_cpu},
                    )
                )
            if memory is None:
                unknown_resources = True
                findings.append(
                    _finding(
                        "resource.training.memory_unknown",
                        "resource-shape",
                        "unknown",
                        "training memory usage is unavailable; limit cannot be evaluated",
                        tags=("training", "memory", "unknown"),
                    )
                )
            elif float(memory) > max_memory:
                findings.append(
                    _finding(
                        "resource.training.memory_ratio",
                        "resource-shape",
                        "violation",
                        "training memory per node exceeds resource ratio",
                        tags=("training", "memory", "gpu-ratio"),
                        observed={
                            "memory_gib_per_node": float(memory),
                            "gpu_per_node": gpus,
                        },
                        limit={"max_memory_gib_per_node": max_memory},
                    )
                )

    history = workload.setdefault(
        "historical_telemetry",
        {
            "window_hours": policy.low_utilization.window_hours,
            "fetched_at": None,
            "collection_status": "unavailable",
            "gpu_compute_util_avg_pct": None,
            "gpu_memory_util_avg_pct": None,
            "compute_sample_count": 0,
            "memory_sample_count": 0,
        },
    )
    from .models import activity_policy
    cfg = activity_policy(policy,kind) if workload.get("queue_key") else policy.low_utilization
    if kind=="air" and workload.get("queue_key") and workload.get("requested_gpu"):
        for key,ratio,label in (("requested_cpu",policy.inference.cpu_per_gpu,"CPU"),("requested_memory_gib",policy.inference.memory_gib_per_gpu,"GiB 内存")):
            value=workload.get(key)
            if ratio is None or value is None: continue
            maximum=ratio*workload["requested_gpu"]
            if value>maximum:
                findings.append(_finding("resource.inference."+key,"resource-shape","violation",
                    f"推理服务申请 {value:g} {label}，上限 {maximum:g} {label}",observed={key:value},limit={key:maximum}))
    history.setdefault("gpu_power_avg_w", None)
    history.setdefault("power_sample_count", 0)
    raw_power = history.get("gpu_power_avg_w")
    power = None
    if (
        isinstance(raw_power, (int, float))
        and math.isfinite(raw_power)
        and raw_power >= 0
        and (history.get("power_sample_count") or 0) > 0
    ):
        power = float(raw_power)
    history["gpu_power_avg_w"] = power
    power_pct = 100 * power / cfg.gpu_power_limit_w if power is not None else None
    history["gpu_power_util_avg_pct"] = power_pct
    history["gpu_power_limit_w"] = cfg.gpu_power_limit_w
    total_gpu = float(workload.get("total_gpu") or 0)
    compute = history.get("gpu_compute_util_avg_pct")
    memory = history.get("gpu_memory_util_avg_pct")
    compute_available = compute is not None
    memory_available = memory is not None
    power_enabled = cfg.gpu_power_threshold_pct is not None
    power_available = power_enabled and power_pct is not None
    if all(v is None for v in (cfg.gpu_compute_threshold_pct,cfg.gpu_memory_threshold_pct,cfg.gpu_power_threshold_pct)):
        history["evaluation_status"]="disabled"
    elif kind not in {"trainingJob", "aid", "air"} or total_gpu <= 0:
        history["evaluation_status"] = "not-applicable"
    elif runtime is None:
        history["evaluation_status"] = "unavailable"
    elif runtime * 60 < cfg.min_observation_minutes:
        history["evaluation_status"] = "warming-up"
    elif not (compute_available or memory_available or power_available):
        history["evaluation_status"] = "unavailable"
    else:
        history["evaluation_status"] = (
            "evaluated"
            if compute_available
            and memory_available
            and (not power_enabled or power_available)
            else "partial"
        )
        triggered = []
        if cfg.gpu_compute_threshold_pct is not None and compute_available and float(compute) <= cfg.gpu_compute_threshold_pct:
            triggered.append("compute")
        if cfg.gpu_memory_threshold_pct is not None and memory_available and float(memory) <= cfg.gpu_memory_threshold_pct:
            triggered.append("memory")
        if power_available and power_pct <= cfg.gpu_power_threshold_pct:
            triggered.append("power")
        if triggered:
            findings.append(
                _finding(
                    "utilization.low_gpu_activity",
                    "utilization",
                    "violation",
                    "historical GPU "
                    + ", ".join(triggered)
                    + " is at or below its limit",
                    tags=("gpu", "historical", "low-utilization"),
                    observed={
                        "gpu_compute_util_pct": compute,
                        "gpu_memory_util_pct": memory,
                        "gpu_power_avg_w": power,
                        "gpu_power_util_avg_pct": power_pct,
                        "triggered_metrics": triggered,
                        "runtime_hours": round(runtime, 2),
                        "runtime_quality": quality,
                        "runtime_source": source,
                    },
                    limit={
                        "gpu_compute_util_pct": cfg.gpu_compute_threshold_pct,
                        "gpu_memory_util_pct": cfg.gpu_memory_threshold_pct,
                        "gpu_power_threshold_pct": cfg.gpu_power_threshold_pct,
                        "gpu_power_limit_w": cfg.gpu_power_limit_w,
                        "min_observation_minutes": cfg.min_observation_minutes,
                    },
                    window_hours=cfg.window_hours,
                )
            )

    unique = {item["code"] + repr(item.get("observed")): item for item in findings}
    findings = sorted(
        unique.values(),
        key=lambda item: (item["category"], item["code"], item["message"]),
    )
    if any(item.get("status") == "violation" for item in findings):
        status = "violation"
    elif unknown_resources or any(item.get("status") == "unknown" for item in findings):
        status = "unknown"
    else:
        status = "compliant"
    return status, findings
