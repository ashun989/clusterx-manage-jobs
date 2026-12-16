"""Workspace resource shapes for the PT monitor."""

from __future__ import annotations

from . import clusterx as sdk


def cpu_spot(raw, qid, workspace):
    """Accept only this workspace's CPU development instances in the same region."""
    region, sep, _ = qid.partition("/clusters/")
    path = str(raw.get("id") or "").lstrip("/")
    if not sep or not workspace or not path.startswith(workspace.strip("/") + "/aids/"):
        return False
    prefix = region + "/clusters/cluster-cpu/queues/"
    queues = set()
    for key in ("current_properties", "properties"):
        spec = (raw.get(key) or {}).get("workload_properties") or {}
        if not spec:
            continue
        ref = spec.get("queue") or {}
        if not isinstance(ref, dict) or ref.get("type") != "SPOT":
            return False
        identity = ref.get("id") or ""
        if (
            not isinstance(identity, str)
            or not identity.startswith(prefix)
            or not identity[len(prefix) :]
            or "/" in identity[len(prefix) :]
        ):
            return False
        queues.add(identity)
        base = spec.get("base_spec") or {}
        if not base or base.get("accelerate_device_count", 0) not in (0, "0"):
            return False
    return len(queues) == 1


def lws_shapes(lws, parse):
    """LWS size includes the leader. Each role can contain multiple containers."""
    count = lws.get("replicas")
    template = lws.get("leader_worker_template") or {}
    size = template.get("size")
    if type(count) is not int or type(size) is not int or count < 0 or size < 1:
        return []
    shapes = []
    for role, copies in (("leader", 1), ("worker", size - 1)):
        if not copies:
            continue
        pod = template.get(role) or (
            template.get("worker") if role == "leader" else None
        )
        containers = (pod or {}).get("containers") or []
        if not containers:
            return []
        parts = [parse(c.get("resource") or {}) for c in containers]
        shapes.append(
            (
                count * copies,
                {
                    k: sdk._resource_total(parts, k)
                    for k in ("cpu", "memory_gib", "gpu")
                },
            )
        )
    return shapes
