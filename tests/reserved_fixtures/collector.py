from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
import json
import math
import time
from typing import Any, Iterable
from uuid import uuid4

from clusterx_monitor.models import SCHEMA_VERSION


from clusterx_monitor.clusterx import (
    GPU_COMPUTE_UTIL as GPU_COMPUTE_UTIL,
    GPU_MEMORY_UTIL as GPU_MEMORY_UTIL,
    GPU_POWER as GPU_POWER,
    HISTORY_POWER as HISTORY_POWER,
    HISTORY_POWER_SAMPLES as HISTORY_POWER_SAMPLES,
    HISTORY_COMPUTE_UTIL as HISTORY_COMPUTE_UTIL,
    HISTORY_MEMORY_UTIL as HISTORY_MEMORY_UTIL,
    HISTORY_COMPUTE_SAMPLES as HISTORY_COMPUTE_SAMPLES,
    HISTORY_MEMORY_SAMPLES as HISTORY_MEMORY_SAMPLES,
    CONSOLE_ORIGIN as CONSOLE_ORIGIN,
    CONSOLE_ROUTES as CONSOLE_ROUTES,
    NODE_PAGE_SIZE as NODE_PAGE_SIZE,
    MAX_NODE_PAGES as MAX_NODE_PAGES,
    MAX_PAGE_ITEMS as MAX_PAGE_ITEMS,
    RESOURCE_ID_PATTERN as RESOURCE_ID_PATTERN,
    _response_total as _response_total,
    _training_job_page as _training_job_page,
    _list_training_jobs_page as _list_training_jobs_page,
    _config_segment as _config_segment,
    _workload_console_url as _workload_console_url,
    resource_number as resource_number,
    _clean as _clean,
    _optional_number as _optional_number,
    _optional_resource_number as _optional_resource_number,
    _resource_total as _resource_total,
    _node_hostname as _node_hostname,
    _escape as _escape,
    _query_prometheus as _query_prometheus,
    _prometheus_selector as _prometheus_selector,
    _query_gpu_telemetry as _query_gpu_telemetry,
    _query_workload_history as _query_workload_history,
    _attach_telemetry as _attach_telemetry,
    _parse_time as _parse_time,
    _iso_time as _iso_time,
    _priority as _priority,
    _resource_priority as _resource_priority,
    _workspace_resource_lifecycle as _workspace_resource_lifecycle,
)

def _resource_map(node: dict[str, Any]) -> dict[str, tuple[float, float]]:
    result: dict[str, tuple[float, float]] = {}
    summary = node.get("summary_data") or []
    if not isinstance(summary, list):
        raise RuntimeError("node summary_data must be a list")
    for item in summary:
        if not isinstance(item, dict):
            raise RuntimeError("node summary entry must be an object")
        kind = str(item.get("resource_type") or "").upper()
        unit = str(item.get("unit") or "").strip()
        try:
            if kind == "MEMORY" and unit and unit.lower() not in {"gib", "gi"}:
                allocated = resource_number(f"{item.get('allocated')}{unit}", memory=True)
                total = resource_number(f"{item.get('total')}{unit}", memory=True)
            else:
                allocated = float(item.get("allocated") or 0)
                total = float(item.get("total") or 0)
                if kind == "CPU" and unit.lower() in {"m", "mcpu", "millicpu"}:
                    allocated /= 1000
                    total /= 1000
        except (TypeError, ValueError) as error:
            raise RuntimeError("node resource values must be numeric") from error
        if not math.isfinite(allocated) or not math.isfinite(total) or allocated < 0 or total < 0:
            raise RuntimeError("node resource values must be finite and non-negative")
        result[kind] = (allocated, total)
    return result


def normalize_nodes(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for raw in rows:
        resources = _resource_map(raw)
        nodes.append({
            "node": str(raw.get("name") or ""),
            "id": str(raw.get("id") or ""),
            "host_ip": str(raw.get("host_ip") or ""),
            "hostname": _node_hostname(raw.get("host_ip")),
            "state": str(raw.get("state") or "UNKNOWN"),
            "allocated_gpu": _clean(resources.get("DEVICE", (0, 0))[0]),
            "total_gpu": _clean(resources.get("DEVICE", (0, 0))[1]),
            "allocated_cpu": _clean(resources.get("CPU", (0, 0))[0]),
            "total_cpu": _clean(resources.get("CPU", (0, 0))[1]),
            "allocated_memory_gib": _clean(resources.get("MEMORY", (0, 0))[0]),
            "total_memory_gib": _clean(resources.get("MEMORY", (0, 0))[1]),
            "workloads": {},
            "unattributed": {"gpu": 0, "cpu": 0, "memory_gib": 0},
            "attribution_excess": {"gpu": 0, "cpu": 0, "memory_gib": 0},
            "planning_eligible": True,
            "planning_exclusion_reasons": [],
        })
    return sorted(nodes, key=lambda item: item["node"])


def _list_queue_nodes(cluster: Any, cluster_name: str, queue: str) -> list[dict[str, Any]]:
    """Return a complete, internally consistent bound-node inventory."""
    nodes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    seen_tokens: set[str] = set()
    page_token: str | None = None
    expected_total: int | None = None

    for _ in range(MAX_NODE_PAGES):
        arguments: dict[str, Any] = {
            "cluster": cluster_name,
            "queue": queue,
            "page_size": NODE_PAGE_SIZE,
            "is_bound": True,
        }
        if page_token is not None:
            arguments["page_token"] = page_token
        response = cluster.client.list_queue_nodes(**arguments)
        if not isinstance(response, dict):
            raise RuntimeError("queue node response must be an object")

        page = response.get("nodes")
        if page is None:
            page = []
        if not isinstance(page, list):
            raise RuntimeError("queue node response nodes must be a list")

        page_total = _response_total(response, "queue node")
        if page_total is not None:
            if expected_total is None:
                expected_total = page_total
            elif page_total != expected_total:
                raise RuntimeError("queue node total_size changed during pagination")

        for raw in page:
            if not isinstance(raw, dict):
                raise RuntimeError("queue node entry must be an object")
            node_id = str(raw.get("id") or "")
            node_name = str(raw.get("name") or "")
            if not node_id and not node_name:
                raise RuntimeError("queue node entry has no identity")
            if node_id and node_id in seen_ids:
                raise RuntimeError("queue node pagination returned a duplicate node id")
            if node_name and node_name in seen_names:
                raise RuntimeError("queue node pagination returned a duplicate node name")
            if node_id:
                seen_ids.add(node_id)
            if node_name:
                seen_names.add(node_name)
            nodes.append(raw)

        if len(nodes) > MAX_PAGE_ITEMS:
            raise RuntimeError("queue node pagination exceeded the record limit")

        if expected_total is not None and len(nodes) > expected_total:
            raise RuntimeError("queue node pagination exceeded total_size")

        next_token = response.get("next_page_token")
        if next_token is None or next_token == "":
            if expected_total is not None and len(nodes) != expected_total:
                raise RuntimeError("queue node response is truncated")
            return nodes
        if not isinstance(next_token, str) or not next_token.strip():
            raise RuntimeError("queue node next_page_token must be a non-empty string")
        if not page:
            raise RuntimeError("queue node pagination returned an empty non-final page")
        if expected_total is not None and len(nodes) >= expected_total:
            raise RuntimeError("queue node pagination continued after total_size")
        if next_token in seen_tokens:
            raise RuntimeError("queue node pagination cursor repeated")
        seen_tokens.add(next_token)
        page_token = next_token

    raise RuntimeError("queue node pagination exceeded the page limit")


def _node_signature(rows: Iterable[dict[str, Any]]) -> tuple[Any, ...]:
    return tuple(
        (
            n["node"], n["id"], n["host_ip"], n["state"],
            n["allocated_gpu"], n["total_gpu"],
            n["allocated_cpu"], n["total_cpu"],
            n["allocated_memory_gib"], n["total_memory_gib"],
        )
        for n in normalize_nodes(rows)
    )


def _list_node_pods(cluster: Any, cluster_name: str, queue: str, node_id: str) -> list[dict[str, Any]]:
    """List pods through the management endpoint's established offset API."""
    client = cluster.client
    path = (
        f"/subscriptions/{client.subscription}/resourceGroups/{client.resource_group}/"
        f"regions/{client.region}/clusters/{cluster_name}/pods"
    )
    result: list[dict[str, Any]] = []
    skip = 0
    seen_offsets: set[int] = set()
    seen_pods: set[str] = set()
    expected_total: int | None = None
    for _ in range(MAX_NODE_PAGES):
        params: dict[str, Any] = {"node_id": node_id, "queue_name": queue, "page_size": 100}
        params["skip"] = skip
        response = client._make_management_request("GET", path, params=params)
        if not isinstance(response, dict):
            raise RuntimeError("pod response must be an object")
        page = response.get("pods") or []
        if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
            raise RuntimeError("pod response pods must be a list of objects")
        for item in page:
            identity = str(item.get("uid") or item.get("id") or item.get("name") or "")
            if identity and identity in seen_pods:
                raise RuntimeError("pod pagination returned a duplicate pod")
            if identity:
                seen_pods.add(identity)
        result.extend(page)
        if len(result) > MAX_PAGE_ITEMS:
            raise RuntimeError("pod pagination exceeded the record limit")
        page_total = _response_total(response, "pod", default=expected_total)
        if page_total is not None:
            if expected_total is not None and page_total != expected_total:
                raise RuntimeError("pod total_size changed during pagination")
            expected_total = page_total
        total = expected_total if expected_total is not None else len(result)
        next_token = response.get("next_page_token")
        if not page:
            if next_token not in (None, ""):
                raise RuntimeError("pod pagination continued after final page")
            return result
        if len(result) >= total:
            if next_token not in (None, ""):
                raise RuntimeError("pod pagination continued after total_size")
            return result
        next_skip = skip + len(page)
        if next_skip <= skip or next_skip in seen_offsets:
            raise RuntimeError("pod pagination made no progress")
        seen_offsets.add(next_skip)
        skip = next_skip
    raise RuntimeError("pod pagination exceeded the page limit")


def _running_training_lifecycle(
    cluster: Any, queue: str,
) -> tuple[dict[str, dict[str, Any]], bool]:
    queue_id = cluster._get_queue_id(queue)
    rows: list[dict[str, Any]] = []
    page_token: str | None = None
    seen_tokens: set[str] = set()
    seen_ids: set[str] = set()
    expected_total: int | None = None
    for _ in range(MAX_NODE_PAGES):
        response = _list_training_jobs_page(cluster, queue_id, "RUNNING", page_token)
        if not isinstance(response, dict):
            raise RuntimeError("training lifecycle response must be an object")
        page = _training_job_page(response, "training lifecycle")
        for item in page:
            identity = str(item.get("uid") or item.get("id") or item.get("name") or "")
            if identity and identity in seen_ids:
                raise RuntimeError("training lifecycle pagination returned a duplicate")
            if identity:
                seen_ids.add(identity)
        rows.extend(page)
        if len(rows) > MAX_PAGE_ITEMS:
            raise RuntimeError("training lifecycle pagination exceeded the record limit")
        page_total = _response_total(response, "training lifecycle", default=expected_total)
        if page_total is not None:
            if expected_total is not None and page_total != expected_total:
                raise RuntimeError("training lifecycle total_size changed during pagination")
            expected_total = page_total
        next_token = response.get("next_page_token")
        if not page:
            if next_token not in (None, ""):
                raise RuntimeError("training lifecycle pagination continued after final page")
            break
        if expected_total is not None and len(rows) >= expected_total:
            if next_token not in (None, ""):
                raise RuntimeError("training lifecycle pagination continued after total_size")
            break
        if next_token in (None, ""):
            # The API may omit a token when the SDK caps the first page.  Keep
            # the rows but report ``complete=False`` from the total_size check.
            break
        if not isinstance(next_token, str) or not next_token.strip():
            raise RuntimeError("training lifecycle response has invalid next_page_token")
        if next_token in seen_tokens:
            raise RuntimeError("training lifecycle pagination cursor repeated")
        seen_tokens.add(next_token)
        page_token = next_token
    else:
        raise RuntimeError("training lifecycle pagination exceeded the page limit")
    result = {}
    for row in rows:
        uid = str(row.get("uid") or "")
        if not uid:
            continue
        status = row.get("status") or {}
        result[uid] = {
            "_resource_id": str(row.get("id") or "") or None,
            "_resource_name": str(row.get("name") or "") or None,
            "resource_create_time": _iso_time(status.get("create_time")),
            "start_time": _iso_time(status.get("start_time")),
            "priority": _resource_priority(row),
            "runtime_source": "training_status_start",
            "runtime_quality": "exact",
        }
    return result, expected_total is None or expected_total <= len(rows)


def _running_aid_lifecycle(cluster: Any) -> tuple[dict[str, dict[str, Any]], bool]:
    rows, complete = _workspace_resource_lifecycle(
        cluster, api_prefix="/aid/v1", resource_name="aids",
    )
    result = {}
    for row in rows:
        uid = str(row.get("uid") or "")
        if uid:
            result[uid] = {
                "_resource_id": str(row.get("id") or "") or None,
                "_resource_name": str(row.get("name") or "") or None,
                "resource_create_time": _iso_time(row.get("create_time")),
                "priority": _resource_priority(row),
            }
    return result, complete


def _pending_workspace_resources(
    cluster: Any, queue: str, *, api_prefix: str, resource_name: str,
    workload_type: str,
) -> tuple[list[dict[str, Any]], bool]:
    """Read queue-scoped pending AID/AIR resources from their resource APIs.

    These APIs are workspace scoped. Filter by the documented lifecycle state,
    then require queue identity on each row before attributing it to this
    queue. Missing queue identity leaves the source incomplete.
    """
    queue_id = cluster._get_queue_id(queue)
    try:
        rows, complete = _workspace_resource_lifecycle(
            cluster, api_prefix=api_prefix, resource_name=resource_name,
            state="PENDING",
        )
    except Exception:
        return [], False

    # Do not count workspace-level rows whose queue cannot be established.
    result: list[dict[str, Any]] = []
    for row in rows:
        spec = row.get("spec") or {}
        if not isinstance(spec, dict):
            spec = {}
        vc_job = spec.get("vc_job") or {}
        if not isinstance(vc_job, dict):
            vc_job = {}
        queue_values = [
            row.get("queue_id"), row.get("queue"), spec.get("queue_id"),
            spec.get("queue"), vc_job.get("queue_id"), vc_job.get("queue"),
        ]
        cluster_scope = spec.get("cluster") or {}
        if isinstance(cluster_scope, dict):
            queue_values.extend((cluster_scope.get("queue_id"), cluster_scope.get("queue")))
        normalized_queues = set()
        for value in queue_values:
            if isinstance(value, dict):
                value = value.get("id") or value.get("name")
            if value not in (None, ""):
                normalized_queues.add(str(value))
        if not normalized_queues:
            complete = False
            continue
        expected_queues = {str(queue_id), str(queue)}
        if not normalized_queues.intersection(expected_queues):
            continue
        if not normalized_queues.issubset(expected_queues):
            complete = False
            continue
        ownership = row.get("ownership") or {}
        if not isinstance(ownership, dict):
            ownership = {}
        status = row.get("status") or {}
        if not isinstance(status, dict):
            status = {}
        tasks = (vc_job.get("tasks") or spec.get("tasks") or [])
        task_resources = []
        for index, task in enumerate(tasks if isinstance(tasks, list) else []):
            if not isinstance(task, dict):
                continue
            resource = task.get("resource_spec") or task.get("resources") or {}
            if not isinstance(resource, dict):
                resource = {}
            replicas = max(0, int(task.get("replicas") or 0))
            gpu = resource.get("accelerate_device_count", resource.get("gpu_count"))
            task_resources.append({
                "name": str(task.get("name") or f"task-{index + 1}"),
                "role": str(task.get("role") or ""),
                "replicas": replicas,
                "gpu_per_replica": _optional_number(gpu),
                "cpu_per_replica": _optional_resource_number(
                    resource.get("cpu_count", resource.get("cpu")),
                ),
                "memory_gib_per_replica": _optional_resource_number(
                    resource.get("memory_gib", resource.get("memory")), memory=True,
                ),
            })
        if not task_resources:
            resource = spec.get("resource_spec") or spec.get("resources") or {}
            if isinstance(resource, dict) and any(
                key in resource for key in (
                    "accelerate_device_count", "gpu_count", "cpu_count", "cpu",
                    "memory_gib", "memory",
                )
            ):
                replicas = max(0, int(spec.get("replicas") or spec.get("num_nodes") or 1))
                task_resources.append({
                    "name": "replica",
                    "role": "",
                    "replicas": replicas,
                    "gpu_per_replica": _optional_number(
                        resource.get("accelerate_device_count", resource.get("gpu_count")),
                    ),
                    "cpu_per_replica": _optional_resource_number(
                        resource.get("cpu_count", resource.get("cpu")),
                    ),
                    "memory_gib_per_replica": _optional_resource_number(
                        resource.get("memory_gib", resource.get("memory")), memory=True,
                    ),
                })
        if not task_resources:
            template = spec.get("template") or {}
            if not isinstance(template, dict):
                template = {}
            template_spec = template.get("spec") or {}
            if not isinstance(template_spec, dict):
                template_spec = {}
            containers = template_spec.get("containers") or []
            if isinstance(containers, list) and containers:
                gpu_values: list[float] = []
                cpu_values: list[float] = []
                memory_values: list[float] = []
                for container in containers:
                    if not isinstance(container, dict):
                        continue
                    resources = container.get("resources") or {}
                    if not isinstance(resources, dict):
                        resources = {}
                    limits = resources.get("limits") or {}
                    requested = resources.get("requests") or {}
                    if not isinstance(limits, dict):
                        limits = {}
                    if not isinstance(requested, dict):
                        requested = {}
                    gpu_value = requested.get(
                        "nvidia.com/gpu",
                        requested.get("accelerate_device_count", limits.get(
                            "nvidia.com/gpu", limits.get("accelerate_device_count"),
                        )),
                    )
                    cpu_value = requested.get("cpu", limits.get("cpu"))
                    memory_value = requested.get("memory", limits.get("memory"))
                    if gpu_value is not None:
                        parsed = _optional_number(gpu_value)
                        if parsed is not None:
                            gpu_values.append(float(parsed))
                    if cpu_value is not None:
                        parsed = _optional_resource_number(cpu_value)
                        if parsed is not None:
                            cpu_values.append(float(parsed))
                    if memory_value is not None:
                        parsed = _optional_resource_number(memory_value, memory=True)
                        if parsed is not None:
                            memory_values.append(float(parsed))
                replicas = max(0, int(spec.get("replicas") or 1))
                task_resources.append({
                    "name": "replica",
                    "role": "",
                    "replicas": replicas,
                    "gpu_per_replica": _clean(sum(gpu_values)),
                    "cpu_per_replica": _clean(sum(cpu_values)) if cpu_values else None,
                    "memory_gib_per_replica": _clean(sum(memory_values)) if memory_values else None,
                })
        active_tasks = [item for item in task_resources if item["replicas"] > 0]

        def requested_total(key: str) -> int | float | None:
            if not active_tasks or any(item[key] is None for item in active_tasks):
                return None
            return _clean(sum(float(item[key]) * item["replicas"] for item in active_tasks))

        created = _parse_time(status.get("create_time") or row.get("create_time"))
        resource_id = str(row.get("id") or "")
        resource_name_value = str(row.get("name") or "")
        user = str(ownership.get("creator_name") or "unknown").lower()
        if user == "unknown" or not (row.get("uid") or resource_name_value or resource_id):
            complete = False
        item = {
            "workload_id": f"{workload_type}:{row.get('uid') or row.get('name') or resource_id}",
            "workload_uid": row.get("uid") or None,
            "workload_name": str(row.get("display_name") or row.get("name") or resource_id),
            "resource_name": resource_name_value,
            "user": user,
            "type": workload_type,
            "status": "PENDING",
            "create_time": created.isoformat() if created else None,
            "resource_create_time": created.isoformat() if created else None,
            "queue_age_seconds": max(0, (datetime.now(timezone.utc) - created).total_seconds()) if created else None,
            "priority": _resource_priority(row),
            "num_nodes": sum(item["replicas"] for item in task_resources),
            "total_gpu": requested_total("gpu_per_replica"),
            "total_cpu": requested_total("cpu_per_replica"),
            "total_memory_gib": requested_total("memory_gib_per_replica"),
            "resource_basis": "requested",
            "task_resources": task_resources,
        }
        console_url = _workload_console_url(
            cluster, workload_type, resource_id=resource_id or None,
            resource_name=resource_name_value,
        )
        if console_url:
            item["console_url"] = console_url
        result.append(item)
    return result, complete


def _available_transition(status: dict[str, Any]) -> str | None:
    transitions = [
        _parse_time(item.get("last_transition_time"))
        for item in status.get("conditions") or []
        if str(item.get("type") or "") == "Available"
        and str(item.get("status") or "").lower() == "true"
    ]
    valid = [item for item in transitions if item is not None]
    return max(valid).isoformat() if valid else None


def _running_air_lifecycle(cluster: Any) -> tuple[dict[str, dict[str, Any]], bool]:
    rows, complete = _workspace_resource_lifecycle(
        cluster, api_prefix="/air/data/v1", resource_name="airs",
    )
    result = {}
    for row in rows:
        uid = str(row.get("uid") or "")
        if not uid:
            continue
        status = row.get("status") or {}
        result[uid] = {
            "_resource_id": str(row.get("id") or "") or None,
            "_resource_name": str(row.get("name") or "") or None,
            "resource_create_time": _iso_time(status.get("create_time")),
            "start_time": _available_transition(status),
            "priority": _resource_priority(row),
            "runtime_source": "air_available_condition",
            "runtime_quality": "observed",
        }
    return result, complete


def _aid_pod_start_times(
    cluster: Any, resource_id: str, pod_uids: set[str],
) -> dict[str, str]:
    if not resource_id or not pod_uids:
        return {}
    client = cluster.client
    path = f"/aid/v1/{resource_id.lstrip('/')}".rstrip("/") + "/events"
    events: list[dict[str, Any]] = []
    page_token: str | None = None
    seen_tokens: set[str] = set()
    seen_events: set[str] = set()
    expected_total: int | None = None
    for _ in range(MAX_NODE_PAGES):
        params: dict[str, Any] = {"page_size": 100, "order_by": "created_at asc"}
        if page_token is not None:
            params["page_token"] = page_token
        response = client._make_signed_base_request(
            client.compute_base_endpoint,
            "GET",
            path,
            params=params,
        )
        if not isinstance(response, dict):
            raise RuntimeError("AID event response must be an object")
        page = response.get("events") or []
        if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
            raise RuntimeError("AID event response events must be a list of objects")
        for event in page:
            identity = json.dumps(event, sort_keys=True, default=str)
            if identity in seen_events:
                raise RuntimeError("AID event pagination returned a duplicate")
            seen_events.add(identity)
        events.extend(page)
        if len(events) > MAX_PAGE_ITEMS:
            raise RuntimeError("AID event pagination exceeded the record limit")
        page_total = _response_total(response, "AID event", default=expected_total)
        if page_total is not None:
            if expected_total is not None and page_total != expected_total:
                raise RuntimeError("AID event total_size changed during pagination")
            expected_total = page_total
        next_token = response.get("next_page_token")
        if not page:
            if next_token not in (None, ""):
                raise RuntimeError("AID event pagination continued after final page")
            break
        if expected_total is not None and len(events) >= expected_total:
            if next_token not in (None, ""):
                raise RuntimeError("AID event pagination continued after total_size")
            break
        if next_token in (None, ""):
            # Without a total_size, a page without a token is the only safe
            # indication that the endpoint reached its end.
            break
        if not isinstance(next_token, str) or not next_token.strip():
            raise RuntimeError("AID event response has invalid next_page_token")
        if next_token in seen_tokens:
            raise RuntimeError("AID event pagination cursor repeated")
        seen_tokens.add(next_token)
        page_token = next_token
    else:
        raise RuntimeError("AID event pagination exceeded the page limit")

    starts: dict[str, list[datetime]] = {uid: [] for uid in pod_uids}
    for event in events:
        involved = event.get("involvedObject") or {}
        uid = str(involved.get("uid") or "")
        if (
            uid not in starts
            or str(event.get("type") or "") != "Normal"
            or str(event.get("reason") or "") != "Started"
        ):
            continue
        timestamp = _parse_time(event.get("firstTimestamp"))
        if timestamp:
            starts[uid].append(timestamp)
    return {
        uid: max(values).isoformat()
        for uid, values in starts.items()
        if values
    }


def _pending_workloads(cluster: Any, queue: str) -> tuple[list[dict[str, Any]], bool]:
    queue_id = cluster._get_queue_id(queue)
    jobs: list[dict[str, Any]] = []
    page_token: str | None = None
    seen_tokens: set[str] = set()
    seen_job_ids: set[str] = set()
    expected_total: int | None = None
    for _ in range(MAX_NODE_PAGES):
        response = _list_training_jobs_page(cluster, queue_id, "PENDING", page_token)
        if not isinstance(response, dict):
            raise RuntimeError("pending workload response must be an object")
        page = _training_job_page(response, "pending workload")
        duplicate = False
        for item in page:
            identity = str(item.get("uid") or item.get("id") or item.get("name") or "")
            if identity and identity in seen_job_ids:
                duplicate = True
            if identity:
                seen_job_ids.add(identity)
        if duplicate:
            raise RuntimeError("pending workload pagination returned a duplicate")
        jobs.extend(page)
        if len(jobs) > MAX_PAGE_ITEMS:
            raise RuntimeError("pending workload pagination exceeded the record limit")
        page_total = _response_total(response, "pending workload", default=expected_total)
        if page_total is not None:
            if expected_total is not None and page_total != expected_total:
                raise RuntimeError("pending workload total_size changed during pagination")
            expected_total = page_total
        next_token = response.get("next_page_token")
        if not page:
            if next_token not in (None, ""):
                raise RuntimeError("pending workload pagination continued after final page")
            break
        if expected_total is not None and len(jobs) >= expected_total:
            if next_token not in (None, ""):
                raise RuntimeError("pending workload pagination continued after total_size")
            break
        if next_token in (None, ""):
            break
        if not isinstance(next_token, str) or not next_token.strip():
            raise RuntimeError("pending workload response has invalid next_page_token")
        if next_token in seen_tokens:
            raise RuntimeError("pending workload pagination cursor repeated")
        seen_tokens.add(next_token)
        page_token = next_token
    else:
        raise RuntimeError("pending workload pagination exceeded the page limit")
    complete = expected_total is None or expected_total <= len(jobs)
    now = datetime.now(timezone.utc)
    result = []
    for job in jobs:
        spec = job.get("spec") or {}
        tasks = ((spec.get("vc_job") or {}).get("tasks") or [])
        task_resources = []
        for index, task in enumerate(tasks):
            resource = task.get("resource_spec") or {}
            replicas = max(0, int(task.get("replicas") or 0))
            task_resources.append({
                "name": str(task.get("name") or f"task-{index + 1}"),
                "role": str(task.get("role") or ""),
                "replicas": replicas,
                "gpu_per_replica": _optional_number(resource.get("accelerate_device_count")) or 0,
                "cpu_per_replica": _optional_resource_number(resource.get("cpu_count")),
                "memory_gib_per_replica": _optional_resource_number(resource.get("memory_gib"), memory=True),
            })
        resource_shapes = {
            (
                item["gpu_per_replica"],
                item["cpu_per_replica"],
                item["memory_gib_per_replica"],
            )
            for item in task_resources
        }
        homogeneous = len(resource_shapes) == 1
        per_replica = task_resources[0] if homogeneous and task_resources else {}
        active_tasks = [item for item in task_resources if item["replicas"] > 0]

        def requested_total(key: str) -> int | float | None:
            if not active_tasks or any(item[key] is None for item in active_tasks):
                return None
            return _clean(sum(float(item[key]) * item["replicas"] for item in active_tasks))

        status = job.get("status") or {}
        created = _parse_time(status.get("create_time"))
        pending_user = str((job.get("ownership") or {}).get("creator_name") or "unknown").lower()
        if pending_user == "unknown" or not job.get("name"):
            complete = False
        item = {
            "workload_id": str(job.get("name") or ""),
            "workload_uid": job.get("uid") or None,
            "queue_transition_time": _iso_time(status.get("update_time")),
            "workload_name": str(job.get("display_name") or job.get("name") or ""),
            "resource_name": str(job.get("name") or ""),
            "user": pending_user,
            "type": "trainingJob",
            "status": "PENDING",
            "create_time": created.isoformat() if created else None,
            "resource_create_time": created.isoformat() if created else None,
            "queue_age_seconds": max(0, (now - created).total_seconds()) if created else None,
            "priority": _resource_priority(job),
            "num_nodes": sum(item["replicas"] for item in task_resources),
            "gpus_per_node": per_replica.get("gpu_per_replica"),
            "cpus_per_node": per_replica.get("cpu_per_replica"),
            "memory_per_node_gib": per_replica.get("memory_gib_per_replica"),
            "total_gpu": requested_total("gpu_per_replica") or 0,
            "total_cpu": requested_total("cpu_per_replica"),
            "total_memory_gib": requested_total("memory_gib_per_replica"),
            "resource_basis": "requested",
            "task_resources": task_resources,
        }
        console_url = _workload_console_url(
            cluster, "trainingJob", resource_id=job.get("id"),
            resource_name=job.get("name"),
            workspace=(job.get("workspace") or {}).get("name")
            if isinstance(job.get("workspace"), dict) else None,
        )
        if console_url:
            item["console_url"] = console_url
        result.append(item)

    # AID and AIR resources are listed through their workspace resource APIs.
    # Include them in pressure accounting even when their request shape is not
    # exposed; the node allocation planner separately treats unknown shapes as
    # incomplete demand evidence.
    for api_prefix, resource_name, workload_type in (
        ("/aid/v1", "aids", "aid"),
        ("/air/data/v1", "airs", "air"),
    ):
        rows, source_complete = _pending_workspace_resources(
            cluster, queue, api_prefix=api_prefix,
            resource_name=resource_name, workload_type=workload_type,
        )
        result.extend(rows)
        complete = complete and source_complete
    return result, complete


class ClusterCollector:
    def __init__(self, cluster: Any, queue: str, cluster_name: str, *, gateway: Any = None) -> None:
        self.cluster = cluster
        self.queue = queue
        self.cluster_name = cluster_name
        if gateway is None:
            from .gateway import ClusterxGateway
            gateway = ClusterxGateway(cluster)
        self.gateway = gateway
        self._history_cache: dict[str, dict[str, float]] = {}
        self._history_fetched_at: datetime | None = None
        self._history_last_attempt_at: datetime | None = None
        self._history_window_hours: int | None = None
        self._history_query_available = False
        self._lifecycle_cache: dict[str, dict[str, Any]] = {}
        self._aid_pod_start_cache: dict[str, str] = {}

    def get_realtime_log(self, resource_name: str, worker: str, lines: int) -> str:
        """Fetch one explicitly selected Worker log outside snapshot collection."""
        return self.gateway.realtime_log(resource_name, worker, lines)

    def _enrich_lifecycle(
        self, workloads: dict[str, dict[str, Any]], warnings: list[str],
    ) -> None:
        current_ids = set(workloads)
        self._lifecycle_cache = {
            key: value for key, value in self._lifecycle_cache.items() if key in current_ids
        }

        fetchers = {
            "trainingJob": lambda: self.gateway.running_training_lifecycle(self.queue),
            "aid": lambda: self.gateway.running_aid_lifecycle(),
            "air": lambda: self.gateway.running_air_lifecycle(),
        }
        for kind, fetch in fetchers.items():
            if not any(item.get("type") == kind for item in workloads.values()):
                continue
            try:
                rows, complete = fetch()
                for workload_id, values in rows.items():
                    cached = self._lifecycle_cache.setdefault(workload_id, {})
                    cached.update({key: value for key, value in values.items() if value is not None})
                if not complete:
                    warnings.append(f"{kind} lifecycle inventory is incomplete")
            except Exception:
                warnings.append(f"{kind} lifecycle inventory is unavailable")

        aid_workloads = [item for item in workloads.values() if item.get("type") == "aid"]
        current_aid_pods = {
            str(placement.get("_pod_uid") or "")
            for item in aid_workloads
            for placement in item.get("placements") or []
            if placement.get("_pod_uid")
        }
        self._aid_pod_start_cache = {
            key: value for key, value in self._aid_pod_start_cache.items()
            if key in current_aid_pods
        }
        unresolved = []
        for workload in aid_workloads:
            pod_uids = {
                str(item.get("_pod_uid") or "")
                for item in workload.get("placements") or []
                if item.get("_pod_uid")
            }
            if pod_uids and not pod_uids.issubset(self._aid_pod_start_cache):
                unresolved.append((workload, pod_uids))
        failures = 0
        if unresolved:
            pool = ThreadPoolExecutor(max_workers=min(8, len(unresolved)), thread_name_prefix="monitor-aid")
            try:
                futures = {
                    pool.submit(
                        _aid_pod_start_times,
                        self.cluster,
                        str(workload.get("_resource_id") or ""),
                        pod_uids,
                    ): pod_uids
                    for workload, pod_uids in unresolved
                }
                done, pending_futures = wait(futures, timeout=20)
                failures += len(pending_futures)
                for future in done:
                    try:
                        self._aid_pod_start_cache.update(future.result())
                    except Exception:
                        failures += 1
                for future in pending_futures:
                    future.cancel()
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
        if failures:
            warnings.append(f"AID start events are unavailable for {failures} workloads")

        for workload_id, workload in workloads.items():
            cached = self._lifecycle_cache.get(workload_id) or {}
            resource_name = workload.get("resource_name") or cached.get("_resource_name")
            workload["resource_name"] = str(resource_name or "")
            workload["console_url"] = _workload_console_url(
                self.cluster, str(workload.get("type") or ""),
                resource_id=workload.get("_resource_id") or cached.get("_resource_id"),
                resource_name=resource_name,
                workspace=workload.get("workspace"),
            )
            workload["resource_create_time"] = cached.get("resource_create_time")
            workload["priority"] = cached.get("priority") or workload.get("priority")
            start_time = cached.get("start_time")
            source = cached.get("runtime_source")
            quality = cached.get("runtime_quality")
            if workload.get("type") == "aid":
                pod_uids = {
                    str(item.get("_pod_uid") or "")
                    for item in workload.get("placements") or []
                    if item.get("_pod_uid")
                }
                if pod_uids and pod_uids.issubset(self._aid_pod_start_cache):
                    start_time = max(self._aid_pod_start_cache[uid] for uid in pod_uids)
                    source = "aid_pod_started_event"
                    quality = "observed"
            workload["start_time"] = start_time
            if start_time:
                anchor = start_time
            elif workload.get("create_time"):
                anchor = workload.get("create_time")
                source = "pod_create_time"
                quality = "estimated"
            elif workload.get("resource_create_time"):
                anchor = workload.get("resource_create_time")
                source = "resource_create_time"
                quality = "estimated"
            else:
                anchor = None
                source = None
                quality = "unavailable"
            workload["runtime_anchor_time"] = anchor
            workload["runtime_source"] = source
            workload["runtime_quality"] = quality
            workload["runtime_estimated"] = quality == "estimated"
            workload.pop("_resource_id", None)
            if workload.get("console_url") is None:
                workload.pop("console_url", None)
            for placement in workload.get("placements") or []:
                placement.pop("_pod_uid", None)

    def collect(
        self, *, telemetry_minutes: int = 5,
        historical_window_hours: int = 24,
        historical_refresh_minutes: int = 5,
        deadline_seconds: float = 90.0,
    ) -> dict[str, Any]:
        started = time.monotonic()
        raw_nodes = self.gateway.list_queue_nodes(self.cluster_name, self.queue)
        nodes = normalize_nodes(raw_nodes)
        pods_by_node: dict[str, list[dict[str, Any]]] = {}
        nodes_to_fetch = nodes
        for _ in range(4):
            occupied = [
                item for item in nodes_to_fetch
                if item["allocated_gpu"] or item["allocated_cpu"] or item["allocated_memory_gib"]
            ]
            failures: list[str] = []
            if occupied:
                pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="monitor-pod")
                try:
                    futures = {
                        pool.submit(self.gateway.list_node_pods, self.cluster_name, self.queue, item["id"]): item["node"]
                        for item in occupied
                    }
                    remaining = max(0.01, deadline_seconds - (time.monotonic() - started))
                    done, pending_futures = wait(futures, timeout=remaining)
                    for future in pending_futures:
                        failures.append(futures[future])
                        future.cancel()
                    for future in done:
                        name = futures[future]
                        try:
                            pods_by_node[name] = future.result()
                        except Exception:
                            failures.append(name)
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
            if failures:
                raise RuntimeError(f"pod workload mapping failed for {len(failures)} occupied nodes")

            # Reconcile only changed nodes while the Pod mapping is fresh.
            # Slow lifecycle and telemetry queries below do not affect it.
            after = self.gateway.list_queue_nodes(self.cluster_name, self.queue)
            before_signature = {row[0]: row for row in _node_signature(raw_nodes)}
            after_signature = {row[0]: row for row in _node_signature(after)}
            if before_signature == after_signature:
                break
            changed_names = {
                name for name in before_signature.keys() | after_signature.keys()
                if before_signature.get(name) != after_signature.get(name)
            }
            for name in changed_names:
                pods_by_node.pop(name, None)
            raw_nodes = after
            nodes = normalize_nodes(raw_nodes)
            nodes_to_fetch = [item for item in nodes if item["node"] in changed_names]
        else:
            raise RuntimeError("queue node allocation changed during collection")

        workloads: dict[str, dict[str, Any]] = {}
        hostname_to_node: dict[str, str] = {}
        warnings: list[str] = []
        for node in nodes:
            if node["hostname"]:
                hostname_to_node[node["hostname"]] = node["node"]
            attributed = {"gpu": 0.0, "cpu": 0.0, "memory_gib": 0.0}
            for pod in pods_by_node.get(node["node"], []):
                raw_workload = pod.get("workload") or {}
                workload_id = str(raw_workload.get("uid") or raw_workload.get("id") or "")
                if not workload_id:
                    raise RuntimeError(f"pod workload identity is missing on {node['node']}")
                resource = pod.get("resource") or {}
                placement = {
                    "node": node["node"], "pod": str(pod.get("name") or ""),
                    "gpu": _clean(float(resource.get("accelerate_device_count") or 0)),
                    "cpu": _optional_resource_number(resource.get("cpu")),
                    "memory_gib": _optional_resource_number(resource.get("memory"), memory=True),
                    "_pod_uid": str(pod.get("uid") or ""),
                }
                for key in attributed:
                    if placement[key] is not None:
                        attributed[key] += float(placement[key])
                node_row = node["workloads"].setdefault(workload_id, {"gpu": 0, "cpu": 0, "memory_gib": 0})
                for key in node_row:
                    if placement[key] is not None:
                        node_row[key] = _clean(float(node_row[key]) + float(placement[key]))
                ownership = pod.get("ownership") or {}
                workspace = pod.get("workspace") or {}
                workload = workloads.setdefault(workload_id, {
                    "workload_id": workload_id,
                    "workload_uid": raw_workload.get("uid") or None,
                    "workload_name": str(raw_workload.get("display_name") or raw_workload.get("name") or workload_id),
                    "user": str(ownership.get("creator_name") or "unknown").lower(),
                    "type": str(raw_workload.get("type") or "unknown"),
                    "workspace": str(workspace.get("name") or ""),
                    "resource_name": str(raw_workload.get("name") or ""),
                    "create_time": None, "start_time": None,
                    "priority": _resource_priority(raw_workload),
                    "_resource_id": str(raw_workload.get("id") or ""),
                    "placements": [], "gpus": [], "total_gpu": 0,
                    "total_cpu": None, "total_memory_gib": None,
                    "resource_basis": "attributed", "task_resources": [],
                })
                if raw_workload.get("uid"):
                    workload["workload_uid"] = raw_workload["uid"]
                if raw_workload.get("id"):
                    workload["_resource_id"] = str(raw_workload["id"])
                if raw_workload.get("name"):
                    workload["resource_name"] = str(raw_workload["name"])
                timestamp = _parse_time(pod.get("create_time"))
                current = _parse_time(workload.get("create_time"))
                if timestamp and (current is None or timestamp < current):
                    workload["create_time"] = timestamp.isoformat()
                workload["placements"].append(placement)
            allocated = {
                "gpu": float(node["allocated_gpu"]), "cpu": float(node["allocated_cpu"]),
                "memory_gib": float(node["allocated_memory_gib"]),
            }
            for key, value in allocated.items():
                delta = value - attributed[key]
                if delta > 1e-6:
                    node["unattributed"][key] = _clean(delta)
                elif delta < -1e-6:
                    node["attribution_excess"][key] = _clean(-delta)
                    warnings.append(f"Pod-attributed {key} exceeds node allocation on {node['node']}")
            excess = node["attribution_excess"]
            if any(float(value or 0) > 0 for value in excess.values()):
                node["planning_eligible"] = False
                node["planning_exclusion_reasons"] = ["attribution.resource_excess"]
        for workload in workloads.values():
            workload["total_gpu"] = _clean(sum(float(p["gpu"]) for p in workload["placements"]))
            workload["total_cpu"] = _resource_total(workload["placements"], "cpu")
            workload["total_memory_gib"] = _resource_total(workload["placements"], "memory_gib")
        self._enrich_lifecycle(workloads, warnings)

        try:
            telemetry = self.gateway.query_gpu_telemetry(
                self.queue, self.cluster_name, telemetry_minutes,
            )
            warnings.extend(_attach_telemetry(workloads, telemetry, hostname_to_node))
            telemetry_available = True
        except Exception:
            _attach_telemetry(workloads, [], hostname_to_node)
            telemetry_available = False
            warnings.append("per-GPU telemetry is unavailable")

        history_now = datetime.now(timezone.utc)
        history_due = (
            self._history_last_attempt_at is None
            or self._history_window_hours != historical_window_hours
            or (history_now - self._history_last_attempt_at).total_seconds()
            >= historical_refresh_minutes * 60
        )
        history_available = self._history_query_available and self._history_fetched_at is not None
        if history_due:
            self._history_last_attempt_at = history_now
            self._history_window_hours = historical_window_hours
            try:
                self._history_cache = self.gateway.query_workload_history(
                    self.queue, self.cluster_name, historical_window_hours,
                )
                self._history_fetched_at = history_now
                self._history_query_available = True
                history_available = True
            except Exception:
                self._history_query_available = False
                history_available = False
                warnings.append("historical workload GPU telemetry is unavailable")
        history_fetched_at = self._history_fetched_at.isoformat() if self._history_fetched_at else None
        for workload in workloads.values():
            values = self._history_cache.get(str(workload["workload_id"]), {}) if history_available else {}
            workload["historical_telemetry"] = {
                "window_hours": historical_window_hours,
                "fetched_at": history_fetched_at if history_available else None,
                "collection_status": "available" if values else "unavailable",
                "gpu_power_avg_w": values.get("gpu_power_avg_w"),
                "power_sample_count": int(values.get("power_sample_count", 0)),
                "gpu_compute_util_avg_pct": values.get("gpu_compute_util_avg_pct"),
                "gpu_memory_util_avg_pct": values.get("gpu_memory_util_avg_pct"),
                "compute_sample_count": int(values.get("compute_sample_count", 0)),
                "memory_sample_count": int(values.get("memory_sample_count", 0)),
            }
        try:
            pending, pending_complete = self.gateway.pending_workloads(self.queue)
        except Exception:
            pending, pending_complete = [], False
            warnings.append("pending workload inventory is unavailable")

        if time.monotonic() - started > deadline_seconds:
            raise TimeoutError("collection deadline exceeded")
        generated = datetime.now(timezone.utc)
        return {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": f"{generated.strftime('%Y%m%dT%H%M%S')}-{uuid4().hex[:8]}",
            "generated_at": generated.isoformat(),
            "cluster": self.cluster_name,
            "queue": self.queue,
            "telemetry_window_minutes": telemetry_minutes,
            "telemetry_available": telemetry_available,
            "historical_telemetry_status": "available" if history_available else "unavailable",
            "nodes": nodes,
            "workloads": sorted(workloads.values(), key=lambda item: (item["user"], item["workload_name"])),
            "pending_workloads": pending,
            "pending_complete": pending_complete,
            "warnings": warnings,
        }
