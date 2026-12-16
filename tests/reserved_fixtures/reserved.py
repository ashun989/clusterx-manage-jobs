"""Offline reserved snapshot evaluator for regression fixtures. Not loaded by PT."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import math
from typing import Any, Iterable


from clusterx_monitor.models import PolicyConfig


from clusterx_monitor.rules import (
    _finding as _finding,
    _set_finding_facets as _set_finding_facets,
    _status_from_findings as _status_from_findings,
    _alert as _alert,
    _sum as _sum,
    _clean as _clean,
    _optional_sum as _optional_sum,
    _telemetry_summary as _telemetry_summary,
    _runtime_hours as _runtime_hours,
    _workload_limits as _workload_limits,
)

from clusterx_monitor.policy import SNAPSHOT_SCHEMA_VERSION
def _annotate_placement_context(
    workload: dict[str, Any], node_owners: dict[str, str], allocation_enabled: bool,
) -> None:
    placements = workload.get("placements") or []
    if not allocation_enabled:
        for placement in placements:
            placement["owner_group"] = None
            placement["ownership"] = "unmanaged"
        workload["placement_context"] = {
            "mode": "unmanaged", "relations": [], "issue": "none", "owner_groups": [],
        }
        return

    relations: set[str] = set()
    owner_groups: set[str] = set()
    for placement in placements:
        node_name = str(placement.get("node") or "")
        owner = node_owners.get(node_name)
        placement["owner_group"] = owner
        if owner is None:
            ownership = "unknown"
        elif owner == str(workload.get("group") or ""):
            ownership = "owned"
        else:
            ownership = "foreign"
            owner_groups.add(owner)
        placement["ownership"] = ownership
        relations.add(ownership)
    ordered_relations = [name for name in ("owned", "foreign", "unknown") if name in relations]
    workload["placement_context"] = {
        "mode": "managed",
        "relations": ordered_relations,
        "issue": "unknown" if "unknown" in relations and "foreign" not in relations else "none",
        "owner_groups": sorted(owner_groups),
    }


def _fits_on_owned_nodes(
    workload: dict[str, Any], group: str, nodes: list[dict[str, Any]],
    node_owners: dict[str, str],
) -> bool:
    """Conservatively prove that every foreign placement fits in owned free capacity."""
    requirements: list[list[float]] = []
    for placement in workload.get("placements") or []:
        if placement.get("ownership") != "foreign":
            continue
        if placement.get("cpu") is None or placement.get("memory_gib") is None:
            return False
        requirements.append([
            float(placement.get("gpu") or 0),
            float(placement["cpu"]),
            float(placement["memory_gib"]),
        ])
    if not requirements:
        return False
    capacities = [
        [
            max(0, float(node.get("total_gpu") or 0) - float(node.get("allocated_gpu") or 0)),
            max(0, float(node.get("total_cpu") or 0) - float(node.get("allocated_cpu") or 0)),
            max(0, float(node.get("total_memory_gib") or 0) - float(node.get("allocated_memory_gib") or 0)),
        ]
        for node in nodes
        if node_owners.get(str(node.get("node"))) == group
        and node.get("state") in {"RUNNING", "IDLE", "MIXED", "running", "idle", "mixed"}
        and bool(node.get("planning_eligible", True))
    ]
    if not capacities:
        return False
    for required in sorted(requirements, key=lambda item: tuple(item), reverse=True):
        choices = [
            (sum(capacity[index] - required[index] for index in range(3)), position)
            for position, capacity in enumerate(capacities)
            if all(capacity[index] >= required[index] for index in range(3))
        ]
        if not choices:
            return False
        _, selected = min(choices)
        capacities[selected] = [
            capacities[selected][index] - required[index] for index in range(3)
        ]
    return True


def _normalize_workload_resources(workload: dict[str, Any]) -> None:
    placements = workload.get("placements") or []
    if placements:
        workload["total_gpu"] = _clean(_sum(item.get("gpu") for item in placements))
        workload["total_cpu"] = _optional_sum(item.get("cpu") for item in placements)
        workload["total_memory_gib"] = _optional_sum(
            item.get("memory_gib") for item in placements
        )
    else:
        workload.setdefault("total_gpu", 0)
        workload.setdefault("total_cpu", None)
        workload.setdefault("total_memory_gib", None)
    workload.setdefault("resource_basis", "attributed")
    workload.setdefault("task_resources", [])


def _node_ownership(
    nodes: Iterable[dict[str, Any]], policy: PolicyConfig,
) -> tuple[dict[str, str], dict[str, list[str]], list[str]]:
    """Resolve one effective owner for every node in this queue.

    Explicit assignments win; live nodes without an explicit assignment belong
    to default. The third return value is the configured-but-missing inventory.
    """
    explicit: dict[str, str] = {}
    configured: dict[str, list[str]] = {}
    for group_name, group in policy.groups.items():
        configured[group_name] = list(group.nodes)
        for node in group.nodes:
            explicit[node] = group_name
    live = {str(node.get("node")) for node in nodes}
    stale = sorted(node for node in explicit if node not in live)
    owners = {
        str(node.get("node")): explicit.get(str(node.get("node")), "default")
        for node in nodes if str(node.get("node"))
    }
    return owners, configured, stale


def apply_policy(raw_snapshot: dict[str, Any], policy: PolicyConfig) -> dict[str, Any]:
    snapshot = deepcopy(raw_snapshot)
    now = datetime.now(timezone.utc)
    nodes = snapshot.get("nodes") or []
    workloads = snapshot.get("workloads") or []
    allocation_enabled = policy.node_allocation.enabled
    node_owners, configured_node_groups, stale_assignments = _node_ownership(nodes, policy)
    for node in nodes:
        node["assigned_group"] = node_owners.get(str(node.get("node"))) if allocation_enabled else None
    planning_excluded_nodes = {
        str(node.get("node")) for node in nodes
        if not bool(node.get("planning_eligible", True))
    }
    bound_gpu = int(_sum(node.get("total_gpu") for node in nodes))
    explicit_named_gpu_quota = sum(
        int(group.gpu_quota)
        for name, group in policy.groups.items()
        if name != "default" and isinstance(group.gpu_quota, int)
    )
    explicit_gpu_quota = sum(
        int(group.gpu_quota)
        for group in policy.groups.values()
        if isinstance(group.gpu_quota, int)
    )
    configured_default_gpu_quota = policy.groups["default"].gpu_quota
    default_gpu_quota = (
        max(0, bound_gpu - explicit_named_gpu_quota)
        if configured_default_gpu_quota == "remainder"
        else int(configured_default_gpu_quota)
        if isinstance(configured_default_gpu_quota, int)
        else None
    )
    user_groups = {
        member: group_name
        for group_name, group in policy.groups.items()
        for member in group.members
    }

    for workload in workloads:
        _normalize_workload_resources(workload)

    for pending_item in snapshot.get("pending_workloads") or []:
        pending_user = str(pending_item.get("user") or "unknown").strip().lower()
        pending_item["user"] = pending_user
        pending_item["group"] = "unattributed" if pending_user == "unknown" else user_groups.get(pending_user, "default")
        pending_item.setdefault("type", "trainingJob")
        pending_item["policy_status"] = "pending"
        pending_item["policy_findings"] = []
        pending_item["placement_context"] = {
            "mode": "managed" if allocation_enabled else "unmanaged",
            "relations": [], "issue": "none", "owner_groups": [],
        }
        _set_finding_facets(pending_item)
        if "total_gpu" not in pending_item:
            pending_item["total_gpu"] = int(pending_item.get("num_nodes") or 0) * int(pending_item.get("gpus_per_node") or 0)
        if "total_cpu" not in pending_item:
            pending_item["total_cpu"] = (
                None if pending_item.get("cpus_per_node") is None else
                _clean(float(pending_item.get("num_nodes") or 0) * float(pending_item["cpus_per_node"]))
            )
        if "total_memory_gib" not in pending_item:
            pending_item["total_memory_gib"] = (
                None if pending_item.get("memory_per_node_gib") is None else
                _clean(float(pending_item.get("num_nodes") or 0) * float(pending_item["memory_per_node_gib"]))
            )
        pending_item.setdefault("resource_basis", "requested")
        pending_item.setdefault("task_resources", [])
        pending_item["placements"] = []
        pending_item["gpus"] = []
        pending_item["telemetry"] = _telemetry_summary([], policy.low_utilization.gpu_power_limit_w)

    pending_workloads = snapshot.get("pending_workloads") or []
    unknown_age_pending = [
        item for item in pending_workloads
        if item.get("queue_age_seconds") is None
    ]
    eligible_pending = [
        item for item in pending_workloads
        if item.get("queue_age_seconds") is not None
        and float(item.get("queue_age_seconds") or 0)
        >= policy.pending_pressure.min_wait_minutes * 60
    ]
    pending_complete = bool(snapshot.get("pending_complete", True))
    pressure_state = (
        "unknown" if not pending_complete or unknown_age_pending else
        "active" if len(eligible_pending) >= policy.pending_pressure.min_jobs else
        "inactive"
    )
    pending_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pending_item in pending_workloads:
        pending_by_group[str(pending_item.get("group") or "unattributed")].append(pending_item)
    group_pending_pressure: dict[str, dict[str, Any]] = {}
    pressure_groups = {*policy.groups, *pending_by_group}
    for group_name in sorted(pressure_groups):
        group_pending = pending_by_group.get(group_name, [])
        group_unknown_age = [
            item for item in group_pending
            if item.get("queue_age_seconds") is None
        ]
        group_eligible = [
            item for item in group_pending
            if item.get("queue_age_seconds") is not None
            and float(item.get("queue_age_seconds") or 0)
            >= policy.pending_pressure.min_wait_minutes * 60
        ]
        group_pending_pressure[group_name] = {
            "state": (
                "unknown" if not pending_complete or group_unknown_age else
                "active" if len(group_eligible) >= policy.pending_pressure.min_jobs else
                "inactive"
            ),
            "eligible_jobs": len(group_eligible),
            "unknown_age_jobs": len(group_unknown_age),
            "min_jobs": policy.pending_pressure.min_jobs,
            "min_wait_minutes": policy.pending_pressure.min_wait_minutes,
        }

    by_user: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    alerts: list[dict[str, Any]] = []
    for workload in workloads:
        user = str(workload.get("user") or "unknown").strip().lower()
        workload["user"] = user
        if user == "unknown":
            group = "unattributed"
        else:
            group = user_groups.get(user, "default")
        workload["group"] = group
        excluded_placements = sorted({
            str(placement.get("node")) for placement in workload.get("placements", [])
            if str(placement.get("node")) in planning_excluded_nodes
        })
        workload["planning_eligible"] = not excluded_placements
        workload["planning_exclusion_reasons"] = (
            ["attribution.resource_excess"] if excluded_placements else []
        )
        workload["planning_excluded_nodes"] = excluded_placements
        _annotate_placement_context(workload, node_owners, allocation_enabled)
        status, findings = _workload_limits(workload, policy, now)
        workload["policy_status"] = status
        workload["policy_findings"] = findings
        _set_finding_facets(workload)
        workload["telemetry"] = _telemetry_summary([workload], policy.low_utilization.gpu_power_limit_w)
        by_user[user].append(workload)
        by_group[group].append(workload)

    # Placement findings are advisory by default and apply only to observed
    # running placements. Pending workloads have no node placement to assess.
    if allocation_enabled:
        group_allocated_gpu = {
            group_name: _sum(item.get("total_gpu") for item in items)
            for group_name, items in by_group.items()
        }
        group_gpu_quota = {
            "default": default_gpu_quota,
            **{
                name: int(group.gpu_quota)
                for name, group in policy.groups.items()
                if name != "default" and isinstance(group.gpu_quota, int)
            },
        }
        group_owned_free_gpu = {
            group_name: _sum(
                max(0, float(node.get("total_gpu") or 0) - float(node.get("allocated_gpu") or 0))
                for node in nodes
                if node_owners.get(str(node.get("node"))) == group_name
            )
            for group_name in policy.groups
        }
        for workload in workloads:
            group = str(workload.get("group") or "")
            if group in {"", "unattributed"}:
                continue
            unknown_nodes = sorted({
                str(placement.get("node"))
                for placement in workload.get("placements") or []
                if placement.get("ownership") == "unknown"
            })
            if unknown_nodes:
                finding = _finding(
                    "placement.owner_unknown", "placement", "unknown",
                    "running workload uses nodes without an effective owner",
                    tags=("placement", "node", "owner-unknown"),
                    observed={"group": group, "nodes": unknown_nodes},
                )
                workload["policy_findings"] = [*workload.get("policy_findings", []), finding]
                workload["policy_status"] = _status_from_findings(
                    workload["policy_findings"], workload.get("policy_status", "compliant"),
                )
                _set_finding_facets(workload)
                alerts.append(_alert(
                    "warning", "placement", workload.get("workload_id"), finding["message"],
                    code=finding["code"], category=finding["category"],
                    subject_type="workload", tags=finding["tags"],
                    observed=finding["observed"], limit=finding["limit"],
                ))
            external_nodes_by_owner: dict[str, set[str]] = defaultdict(set)
            for placement in workload.get("placements") or []:
                node_name = str(placement.get("node"))
                owner = node_owners.get(node_name)
                if owner is not None and owner != group:
                    external_nodes_by_owner[owner].add(node_name)
            if not external_nodes_by_owner:
                continue
            quota = group_gpu_quota.get(group)
            allocated_gpu = group_allocated_gpu.get(group, 0)
            quota_remaining_gpu = None if quota is None else max(0, quota - allocated_gpu)
            workload_gpu = float(workload.get("total_gpu") or 0)
            required_gpu = _sum(
                placement.get("gpu") for placement in workload.get("placements") or []
                if placement.get("ownership") == "foreign"
            )
            quota_sufficient = (
                quota_remaining_gpu is None or quota_remaining_gpu >= required_gpu
            )
            quota_insufficient = not quota_sufficient
            has_owned_capacity = _fits_on_owned_nodes(workload, group, nodes, node_owners)
            issue = "quota_borrowed" if quota_insufficient else "outside_owned_pool"
            workload["placement_context"]["issue"] = issue
            for owner_group, owner_nodes in sorted(external_nodes_by_owner.items()):
                owner_pressure = group_pending_pressure.get(owner_group, {
                    "state": "unknown",
                    "eligible_jobs": 0,
                    "unknown_age_jobs": 0,
                    "min_jobs": policy.pending_pressure.min_jobs,
                    "min_wait_minutes": policy.pending_pressure.min_wait_minutes,
                })
                pressure_status = owner_pressure["state"]
                finding_status = "violation" if pressure_status == "active" else "warning"
                code = "placement.quota_borrowed" if quota_insufficient else "placement.outside_owned_pool"
                message = (
                    "running workload is using another group's nodes without enough remaining GPU quota while the owner group has active pending pressure"
                    if finding_status == "violation" and quota_insufficient else
                    "running workload is using another group's nodes with enough remaining GPU quota while the owner group has active pending pressure"
                    if finding_status == "violation" else
                    "running workload is using another group's nodes without enough remaining GPU quota"
                    if quota_insufficient else
                    "running workload is using another group's nodes with enough remaining GPU quota"
                )
                tags = (
                    "placement", "node", "quota-borrowed" if quota_insufficient else "outside-owned-pool",
                    "pending-pressure" if pressure_status == "active" else
                    "pending-pressure-unknown" if pressure_status == "unknown" else
                    "pending-pressure-inactive",
                )
                finding = _finding(
                    code, "placement", finding_status, message,
                    tags=tags,
                    observed={
                        "group": group,
                        "owner_group": owner_group,
                        "nodes": sorted(owner_nodes),
                        "allocated_gpu": _clean(allocated_gpu),
                        "owned_free_gpu": _clean(group_owned_free_gpu.get(group, 0)),
                        "required_gpu": _clean(required_gpu),
                        "workload_gpu": _clean(workload_gpu),
                        "quota_state": "full" if quota is not None and allocated_gpu >= quota else "headroom",
                        "quota_remaining_gpu": (
                            None if quota_remaining_gpu is None
                            else _clean(quota_remaining_gpu)
                        ),
                        "quota_sufficient_for_foreign_gpu": quota_sufficient,
                        "owned_capacity_sufficient": has_owned_capacity,
                        "owner_pending_pressure": owner_pressure,
                    },
                    limit={"gpu_quota": quota},
                )
                workload["policy_findings"] = [*workload.get("policy_findings", []), finding]
                if finding_status == "warning":
                    alerts_message = (
                        "workload is using another group's nodes without enough remaining GPU quota"
                        if quota_insufficient else
                        "workload is using another group's nodes with enough remaining GPU quota"
                    )
                    alerts.append(_alert(
                        "warning", "placement", workload.get("workload_id"), alerts_message,
                        code=code, category="placement", subject_type="workload",
                        tags=finding["tags"], observed=finding["observed"], limit=finding["limit"],
                    ))
            workload["policy_status"] = _status_from_findings(
                workload["policy_findings"], workload.get("policy_status", "compliant"),
            )
            _set_finding_facets(workload)

    group_summaries: list[dict[str, Any]] = []
    for group_name in [*policy.groups, *(name for name in by_group if name not in policy.groups)]:
        group_workloads = by_group.get(group_name, [])
        gpu = _sum(w.get("total_gpu") for w in group_workloads)
        cpu = _optional_sum(w.get("total_cpu") for w in group_workloads)
        memory = _optional_sum(w.get("total_memory_gib") for w in group_workloads)
        group_config = policy.groups.get(group_name)
        configured_gpu_quota = group_config.gpu_quota if group_config else None
        gpu_quota = (
            default_gpu_quota
            if group_name == "default" and configured_gpu_quota == "remainder"
            else int(configured_gpu_quota)
            if isinstance(configured_gpu_quota, int)
            else None
        )
        cpu_quota = group_config.cpu_quota if group_config else None
        memory_quota = group_config.memory_quota_gib if group_config else None
        resource_values = {
            "gpu": (gpu, gpu_quota, "gpu_quota"),
            "cpu": (cpu, cpu_quota, "cpu_quota"),
            "memory": (memory, memory_quota, "memory_quota_gib"),
        }
        over = [
            resource
            for resource, (observed, limit, _) in resource_values.items()
            if observed is not None and limit is not None and observed > limit
        ]
        unknown_quota_resources = [
            resource
            for resource, (observed, limit, _) in resource_values.items()
            if limit is not None and observed is None
        ]
        status = (
            "unknown" if group_name == "unattributed" else
            "unknown" if unknown_quota_resources else
            "unknown" if pressure_state == "unknown" and over else
            "violation" if pressure_state == "active" and over else
            "burst" if over else
            "compliant"
        )
        quota_findings = []
        for resource in unknown_quota_resources:
            _observed, limit, limit_key = resource_values[resource]
            quota_findings.append(_finding(
                f"quota.{resource}.unknown", "quota", "unknown",
                f"group {resource} usage is unavailable; quota cannot be evaluated",
                tags=("quota", resource, "unknown"),
                limit={limit_key: _clean(limit)},
            ))
        for resource in over:
            observed, limit, limit_key = resource_values[resource]
            quota_findings.append(_finding(
                f"quota.{resource}", "quota", status,
                f"group {resource} usage exceeds quota",
                tags=("quota", resource, "pending-pressure" if pressure_state == "active" else "burst"),
                observed={resource: _clean(observed)},
                limit={limit_key: _clean(limit)},
            ))
        summary = {
            "group": group_name,
            "gpu_quota": gpu_quota,
            "cpu_quota": cpu_quota,
            "memory_quota_gib": memory_quota,
            "allocated_gpu": _clean(gpu),
            "allocated_cpu": None if cpu is None else _clean(cpu),
            "allocated_memory_gib": None if memory is None else _clean(memory),
            "members": sorted({str(w["user"]) for w in group_workloads}),
            "status": status,
            "over_resources": over,
            "pending_pressure": group_pending_pressure.get(group_name, {
                "state": "unknown",
                "eligible_jobs": 0,
                "unknown_age_jobs": 0,
                "min_jobs": policy.pending_pressure.min_jobs,
                "min_wait_minutes": policy.pending_pressure.min_wait_minutes,
            }),
            "policy_findings": quota_findings,
            "telemetry": _telemetry_summary(group_workloads, policy.low_utilization.gpu_power_limit_w),
        }
        _set_finding_facets(summary)
        group_summaries.append(summary)
        if group_name == "unattributed" and group_workloads:
            alerts.append(_alert(
                "warning", "attribution", "unattributed",
                "workloads with unknown ownership are excluded from quota attribution",
                code="attribution.unknown_owner", category="attribution",
                subject_type="group", tags=("ownership", "unattributed"),
            ))
        elif status in {"violation", "unknown"}:
            for finding in quota_findings:
                alerts.append(_alert(
                    "error" if status == "violation" else "warning",
                    "group-quota", group_name, finding["message"],
                    code=finding["code"], category=finding["category"],
                    subject_type="group", tags=finding["tags"],
                ))

    group_states = {item["group"]: item["status"] for item in group_summaries}
    group_summary_map = {item["group"]: item for item in group_summaries}
    user_summaries: list[dict[str, Any]] = []
    for user, items in sorted(by_user.items()):
        group_name = items[0]["group"]
        development_instance_count = sum(
            1 for item in items if str(item.get("type") or "") == "aid"
        )
        direct_user_findings = []
        if (
            user != "unknown"
            and development_instance_count > policy.development.max_instances_per_user
        ):
            direct_user_findings.append(_finding(
                "quota.development.instances_per_user", "quota", "violation",
                "active development instance count exceeds per-user limit",
                tags=("development", "instance-count", "per-user", "quota"),
                observed={"development_instances": development_instance_count},
                limit={"max_instances_per_user": policy.development.max_instances_per_user},
            ))
        user_findings = [
            {**finding, "source_type": "workload", "source_id": str(workload.get("workload_id"))}
            for workload in items for finding in workload.get("policy_findings", [])
        ]
        user_findings.extend(direct_user_findings)
        user_findings.extend(
            {**finding, "source_type": "group", "source_id": group_name}
            for finding in group_summary_map.get(group_name, {}).get("policy_findings", [])
        )
        unique_findings = {
            (item["code"], item.get("source_type"), item.get("source_id"), repr(item.get("observed"))): item
            for item in user_findings
        }
        user_findings = sorted(
            unique_findings.values(),
            key=lambda item: (item["category"], item["code"], item.get("source_id", "")),
        )
        summary = {
            "user": user,
            "group": group_name,
            "workload_count": len(items),
            "development_instance_count": development_instance_count,
            "allocated_gpu": _clean(_sum(w.get("total_gpu") for w in items)),
            "allocated_cpu": _optional_sum(w.get("total_cpu") for w in items),
            "allocated_memory_gib": _optional_sum(w.get("total_memory_gib") for w in items),
            "status": (
                "violation" if direct_user_findings
                or any(w["policy_status"] == "violation" for w in items)
                or group_states.get(group_name) == "violation"
                else "unknown" if group_states.get(group_name) == "unknown"
                else "burst" if group_states.get(group_name) == "burst"
                else "warning" if any(w["policy_status"] == "warning" for w in items)
                else "compliant"
            ),
            "policy_findings": user_findings,
            "telemetry": _telemetry_summary(items, policy.low_utilization.gpu_power_limit_w),
        }
        _set_finding_facets(summary)
        user_summaries.append(summary)
        for finding in direct_user_findings:
            alerts.append(_alert(
                "error", "user-policy", user, finding["message"],
                code=finding["code"], category=finding["category"],
                subject_type="user", tags=finding["tags"],
            ))
    for workload in workloads:
        for finding in workload.get("policy_findings", []):
            if finding.get("status") != "violation":
                continue
            alerts.append(_alert(
                "error", "placement" if finding.get("category") == "placement" else "workload-policy",
                workload.get("workload_id"),
                finding["message"], code=finding["code"],
                category=finding["category"], subject_type="workload",
                tags=finding.get("tags", []), observed=finding.get("observed"),
                limit=finding.get("limit"),
            ))
    if allocation_enabled:
        for node_name in stale_assignments:
            alerts.append(_alert(
                "warning", "placement", node_name,
                "configured node assignment is not present in the current queue inventory",
                code="placement.assignment_stale", category="placement",
                subject_type="node", tags=("placement", "assignment", "stale"),
            ))
        for group_name, group_config in policy.groups.items():
            quota = (
                default_gpu_quota
                if group_name == "default" and group_config.gpu_quota == "remainder"
                else int(group_config.gpu_quota)
                if isinstance(group_config.gpu_quota, int)
                else None
            )
            if quota is None:
                continue
            assigned_capacity = _sum(
                node.get("total_gpu") for node in nodes
                if node_owners.get(str(node.get("node"))) == group_name
            )
            if assigned_capacity < quota:
                alerts.append(_alert(
                    "warning", "placement", group_name,
                    "effective assigned node GPU capacity is below the group GPU quota",
                    code="placement.assignment_capacity_insufficient", category="placement",
                    subject_type="group", tags=("placement", "assignment", "capacity"),
                ))
    if bound_gpu < explicit_gpu_quota:
        alerts.append(_alert(
            "error", "pool-capacity", "queue",
            f"bound GPU capacity {bound_gpu} is below explicit quota {explicit_gpu_quota}",
            code="quota.pool_capacity", category="quota", subject_type="queue",
            tags=("quota", "capacity"),
        ))
    if pressure_state == "unknown":
        pending_unknown_reasons = []
        pending_unknown_tags = ["pending"]
        if not pending_complete:
            pending_unknown_reasons.append("pending workload list is incomplete")
            pending_unknown_tags.append("incomplete")
        if unknown_age_pending:
            pending_unknown_reasons.append(
                f"{len(unknown_age_pending)} pending workload timestamps are unavailable"
            )
            pending_unknown_tags.append("timestamp-unavailable")
        alerts.append(_alert(
            "warning", "pending", "queue",
            f"{' and '.join(pending_unknown_reasons)}; quota pressure is unknown",
            code="quota.pending_pressure_unknown", category="quota",
            subject_type="queue", tags=pending_unknown_tags,
        ))
    if snapshot.get("historical_telemetry_status") == "unavailable":
        alerts.append(_alert(
            "warning", "telemetry", "queue",
            "historical GPU telemetry is unavailable; low-utilization checks were skipped",
            code="telemetry.history_unavailable", category="telemetry",
            subject_type="queue", tags=("historical", "prometheus", "unavailable"),
        ))

    schedulable_states = {"RUNNING", "IDLE", "MIXED", "running", "idle", "mixed"}
    for node in nodes:
        free_gpu = max(0, float(node.get("total_gpu") or 0) - float(node.get("allocated_gpu") or 0))
        free_cpu = max(0, float(node.get("total_cpu") or 0) - float(node.get("allocated_cpu") or 0))
        free_memory = max(0, float(node.get("total_memory_gib") or 0) - float(node.get("allocated_memory_gib") or 0))
        cpu_fit = math.floor(free_cpu / policy.planning.default_cpu_per_gpu)
        memory_fit = math.floor(free_memory / policy.planning.default_memory_gib_per_gpu)
        effective = max(0, min(int(free_gpu), cpu_fit, memory_fit))
        allocated_gpu = float(node.get("allocated_gpu") or 0)
        if node.get("state") not in schedulable_states:
            classification = "unavailable"
        elif not allocated_gpu and not float(node.get("allocated_cpu") or 0) and not float(node.get("allocated_memory_gib") or 0):
            classification = "idle"
        elif allocated_gpu >= float(node.get("total_gpu") or 0) > 0:
            classification = "gpu-full"
        elif free_gpu > effective:
            classification = "cpu-memory-blocked"
        else:
            classification = "fragmented"
        node["free_gpu"] = _clean(free_gpu)
        node["effective_free_gpu"] = effective
        node["stranded_gpu"] = _clean(free_gpu - effective)
        node["classification"] = classification
        if any(float(value or 0) > 0 for value in (node.get("unattributed") or {}).values()):
            alerts.append(_alert(
                "warning", "node-attribution", node.get("node"),
                "allocated node resources could not be attributed to a workload",
                code="attribution.node_resource", category="attribution",
                subject_type="node", tags=("node", "unattributed"),
            ))
        if not bool(node.get("planning_eligible", True)):
            alerts.append(_alert(
                "warning", "node-attribution", node.get("node"),
                "Pod-attributed resources exceed node allocation; node is excluded from planning",
                code="attribution.resource_excess", category="attribution",
                subject_type="node", tags=("node", "attribution-excess", "planning-excluded"),
            ))
        node_workloads = [
            workload for workload in workloads
            if any(str(p.get("node")) == str(node.get("node")) for p in workload.get("placements", []))
        ]
        node_cards = []
        for workload in node_workloads:
            scoped = deepcopy(workload)
            scoped["gpus"] = [card for card in workload.get("gpus", []) if str(card.get("node")) == str(node.get("node"))]
            scoped["total_gpu"] = sum(float(p.get("gpu") or 0) for p in workload.get("placements", []) if str(p.get("node")) == str(node.get("node")))
            node_cards.append(scoped)
        node["telemetry"] = _telemetry_summary(node_cards, policy.low_utilization.gpu_power_limit_w)
    snapshot["capacity"] = {
        "bound_gpu": bound_gpu,
        "schedulable_gpu": int(_sum(
            n.get("total_gpu") for n in nodes
            if n.get("state") in schedulable_states and bool(n.get("planning_eligible", True))
        )),
        "schedulable_free_gpu": int(_sum(
            max(0, float(n.get("total_gpu") or 0) - float(n.get("allocated_gpu") or 0))
            for n in nodes
            if n.get("state") in schedulable_states and bool(n.get("planning_eligible", True))
        )),
        "effective_free_gpu": int(_sum(
            n.get("effective_free_gpu") for n in nodes
            if n.get("state") in schedulable_states and bool(n.get("planning_eligible", True))
        )),
        "allocated_gpu": int(_sum(n.get("allocated_gpu") for n in nodes)),
        "free_gpu": int(_sum(float(n.get("total_gpu") or 0) - float(n.get("allocated_gpu") or 0) for n in nodes)),
        "explicit_gpu_quota": explicit_gpu_quota,
        "default_gpu_quota": default_gpu_quota,
        "planning_eligible_gpu": int(_sum(
            n.get("total_gpu") for n in nodes
            if n.get("state") in schedulable_states and bool(n.get("planning_eligible", True))
        )),
    }
    snapshot["planning_profile"] = policy.planning.model_dump(mode="json")
    snapshot["pending_pressure"] = {
        "state": pressure_state,
        "eligible_jobs": len(eligible_pending),
        "unknown_age_jobs": len(unknown_age_pending),
        "min_jobs": policy.pending_pressure.min_jobs,
        "min_wait_minutes": policy.pending_pressure.min_wait_minutes,
    }
    snapshot["workloads"] = workloads
    snapshot["node_allocation"] = {
        "enabled": allocation_enabled,
        "access_scope": "group-owned" if allocation_enabled else "all",
        "assignments": {
            group_name: sorted(
                node_name for node_name, owner in node_owners.items()
                if owner == group_name
            )
            for group_name in policy.groups
        } if allocation_enabled else {},
        "configured_assignments": {
            group_name: sorted(nodes_for_group)
            for group_name, nodes_for_group in configured_node_groups.items()
        },
    }
    snapshot["users"] = user_summaries
    snapshot["groups"] = group_summaries
    snapshot["alerts"] = alerts
    snapshot["telemetry"] = _telemetry_summary(workloads, policy.low_utilization.gpu_power_limit_w)
    snapshot["schema_version"] = SNAPSHOT_SCHEMA_VERSION
    if not snapshot.get("telemetry_available", True):
        snapshot["telemetry_status"] = "unavailable"
    elif snapshot["telemetry"]["reported_gpu_count"] < snapshot["telemetry"]["allocated_gpu_count"]:
        snapshot["telemetry_status"] = "partial"
    else:
        snapshot["telemetry_status"] = "available"
    return snapshot
