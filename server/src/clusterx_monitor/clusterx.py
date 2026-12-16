from __future__ import annotations

from datetime import datetime, timezone
from ipaddress import IPv4Address, ip_address
import math
import re
from typing import Any, Iterable
from urllib.parse import quote, urlencode


GPU_COMPUTE_UTIL = "gpu-compute-util"


GPU_MEMORY_UTIL = "gpu-memory-util"


GPU_POWER = "gpu-power"


HISTORY_POWER = "history-gpu-power"


HISTORY_POWER_SAMPLES = "history-gpu-power-samples"


HISTORY_COMPUTE_UTIL = "history-gpu-compute-util"


HISTORY_MEMORY_UTIL = "history-gpu-memory-util"


HISTORY_COMPUTE_SAMPLES = "history-gpu-compute-samples"


HISTORY_MEMORY_SAMPLES = "history-gpu-memory-samples"


CONSOLE_ORIGIN = "https://console.d.pjlab.org.cn"


CONSOLE_ROUTES = {
    "trainingJob": ("training/detail/", "trainingJobs"),
    "aid": ("development/detail", "aids"),
    "air": ("air/detail/", "airs"),
}


NODE_PAGE_SIZE = 100


MAX_NODE_PAGES = 1000


MAX_PAGE_ITEMS = 100_000


RESOURCE_ID_PATTERN = re.compile(
    r"^/subscriptions/([^/]+)/resourceGroups/([^/]+)/regions/([^/]+)/"
    r"workspaces/([^/]+)/(trainingJobs|aids|airs)/([^/]+)$"
)


def _response_total(
    response: dict[str, Any], context: str, *, default: int | None = None
) -> int | None:
    """Parse the current Clusterx pagination field.

    Clusterx 2026.8.19 consistently names the field ``total_size``.  Older
    monitor code accepted the undocumented ``total`` alias, which made a
    response from a stale endpoint look valid and could silently publish an
    incomplete inventory.  Keep the parser strict so an API migration fails
    loudly instead of changing completeness semantics.
    """
    if "total" in response:
        raise RuntimeError(f"{context} response uses unsupported total field")
    if "total_size" not in response:
        return default
    raw_total = response["total_size"]
    if isinstance(raw_total, bool):
        raise RuntimeError(f"{context} total_size must be an integer")
    try:
        total = int(raw_total)
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"{context} total_size must be an integer") from error
    if isinstance(raw_total, float) and not raw_total.is_integer():
        raise RuntimeError(f"{context} total_size must be an integer")
    if total < 0:
        raise RuntimeError(f"{context} total_size must be non-negative")
    return total


def _training_job_page(response: dict[str, Any], context: str) -> list[dict[str, Any]]:
    """Return a typed TrainingJob page using the current snake-case key."""
    if "trainingJobs" in response:
        raise RuntimeError(f"{context} response uses unsupported trainingJobs field")
    if "training_jobs" not in response:
        return []
    page = response["training_jobs"]
    if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
        raise RuntimeError(f"{context} jobs must be a list of objects")
    return page


def _list_training_jobs_page(
    cluster: Any,
    queue_id: str,
    state: str,
    page_token: str | None,
) -> dict[str, Any]:
    """Fetch one TrainingJob page using the 2026.8.19 token contract.

    The installed SDK exposes ``page_token`` in the public API documentation
    but its convenience method has not yet added the keyword.  Use that
    method for the first request (preserving its authentication setup) and
    the same client's signed request primitive for subsequent pages.
    """
    filter_str = f'queue_id="{queue_id}" AND state="{state}"'
    client = cluster.client
    if page_token is None:
        return client.list_training_jobs(filter_str=filter_str, page_size=1000)
    path = f"{client._get_base_path()}trainingJobs"
    return client._make_request(
        "GET",
        path,
        params={"filter": filter_str, "page_size": 1000, "page_token": page_token},
    )


def _config_segment(cluster: Any, key: str) -> str | None:
    cfg = getattr(cluster, "cfg", None)
    value = cfg.get(key) if isinstance(cfg, dict) else None
    if not isinstance(value, str) or not value or any(char in value for char in "/?#"):
        return None
    return value


def _workload_console_url(
    cluster: Any,
    kind: str,
    *,
    resource_id: Any = None,
    resource_name: Any = None,
    workspace: Any = None,
) -> str | None:
    route = CONSOLE_ROUTES.get(kind)
    if route is None:
        return None
    detail_path, collection = route
    rid = str(resource_id or "")
    match = RESOURCE_ID_PATTERN.fullmatch(rid)
    if match and match.group(5) == collection:
        region = match.group(3)
    else:
        name = str(resource_name or "")
        workspace_name = str(workspace or "") or (
            _config_segment(cluster, "workspace") or ""
        )
        scope = {
            "subscription": _config_segment(cluster, "subscription"),
            "resource_group": _config_segment(cluster, "resource_group"),
            "region": _config_segment(cluster, "region"),
            "workspace": workspace_name
            if workspace_name and not any(char in workspace_name for char in "/?#")
            else None,
            "name": name if name and not any(char in name for char in "/?#") else None,
        }
        if any(value is None for value in scope.values()):
            return None
        region = str(scope["region"])
        rid = (
            f"/subscriptions/{scope['subscription']}/resourceGroups/{scope['resource_group']}/"
            f"regions/{region}/workspaces/{scope['workspace']}/{collection}/{scope['name']}"
        )
    return f"{CONSOLE_ORIGIN}/{quote(region, safe='')}/ssp/model/{detail_path}?{urlencode({'rid': rid})}"


def resource_number(value: Any, *, memory: bool = False) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    match = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)\s*(m|[KMGTPE]i?B?)?\s*", str(value), re.I
    )
    if not match:
        raise ValueError(f"unsupported resource value: {value!r}")
    number = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if not memory:
        return number / 1000 if unit == "m" else number
    factors = {
        "": 1 / 1024**3,
        "b": 1 / 1024**3,
        "k": 1000 / 1024**3,
        "kb": 1000 / 1024**3,
        "m": 1000**2 / 1024**3,
        "mb": 1000**2 / 1024**3,
        "g": 1000**3 / 1024**3,
        "gb": 1000**3 / 1024**3,
        "t": 1000**4 / 1024**3,
        "tb": 1000**4 / 1024**3,
        "ki": 1024 / 1024**3,
        "kib": 1024 / 1024**3,
        "mi": 1024**2 / 1024**3,
        "mib": 1024**2 / 1024**3,
        "gi": 1,
        "gib": 1,
        "ti": 1024,
        "tib": 1024,
    }
    if unit not in factors:
        raise ValueError(f"unsupported memory unit: {value!r}")
    return number * factors[unit]


def _clean(value: float) -> int | float:
    return (
        int(round(value))
        if math.isclose(value, round(value), abs_tol=1e-9)
        else round(value, 6)
    )


def _optional_number(value: Any) -> int | float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return _clean(number) if math.isfinite(number) and number >= 0 else None


def _optional_resource_number(
    value: Any, *, memory: bool = False
) -> int | float | None:
    if value is None or value == "":
        return None
    try:
        number = resource_number(value, memory=memory)
    except (TypeError, ValueError):
        return None
    return _clean(number) if math.isfinite(number) and number >= 0 else None


def _resource_total(rows: Iterable[dict[str, Any]], key: str) -> int | float | None:
    values = [row.get(key) for row in rows]
    if not values or any(value is None for value in values):
        return None
    return _clean(sum(float(value) for value in values))


def _node_hostname(value: object) -> str | None:
    """Convert an authoritative node IPv4 address to Clusterx's hostname."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        address = ip_address(raw)
    except ValueError:
        return None
    if not isinstance(address, IPv4Address):
        return None
    return "host-" + str(address).replace(".", "-")


def _escape(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _query_prometheus(cluster: Any, promql: str) -> list[dict[str, Any]]:
    from clusterx.launcher.ssp.prometheus_stats import build_cache_path, get_query_token

    cache_path = build_cache_path(
        cluster.cfg["subscription"],
        cluster.cfg["resource_group"],
        cluster.cfg["region"],
        cluster.cfg["workspace"],
    )
    token = get_query_token(cluster.client, cache_path=cache_path)["query_token"]
    try:
        response = cluster.client.query_prometheus(token, promql)
    except Exception as error:
        code = getattr(getattr(error, "response", None), "status_code", None)
        if code not in {401, 403}:
            raise
        cache_path.unlink(missing_ok=True)
        token = get_query_token(cluster.client, cache_path=cache_path)["query_token"]
        response = cluster.client.query_prometheus(token, promql)
    if response.get("status") not in {None, "success"}:
        raise RuntimeError(
            f"Prometheus query failed: {response.get('error') or response}"
        )
    return list((response.get("data") or {}).get("result") or [])


def _prometheus_selector(cluster: Any, queue: str, cluster_name: str) -> str:
    labels = {
        "label_resource_compute_sensecore_cn_workspace_name": cluster.cfg["workspace"],
        "label_resource_compute_sensecore_cn_cluster_name": cluster_name,
        "label_resource_compute_sensecore_cn_queue_name": queue,
    }
    return ",".join(f'{key}="{_escape(value)}"' for key, value in labels.items())


def _query_gpu_telemetry(
    cluster: Any, queue: str, cluster_name: str, minutes: int
) -> list[dict[str, Any]]:
    selector = _prometheus_selector(cluster, queue, cluster_name)
    expressions = [
        "label_replace("
        f"avg_over_time(lepton__ssp__gpu_util{{{selector}}}[{minutes}m]),"
        f'"monitor_metric","{GPU_COMPUTE_UTIL}","__name__",".*")',
        "label_replace(100 * "
        f"avg_over_time(lepton__ssp__gpu_memory_used__MiB{{{selector}}}[{minutes}m]) / "
        f"avg_over_time(lepton__ssp__gpu_memory_total__MiB{{{selector}}}[{minutes}m]),"
        f'"monitor_metric","{GPU_MEMORY_UTIL}","__name__",".*")',
        "label_replace("
        f"avg_over_time(lepton__ssp__gpu_power_usage{{{selector}}}[{minutes}m]),"
        f'"monitor_metric","{GPU_POWER}","__name__",".*")',
    ]
    return _query_prometheus(cluster, " or ".join(f"({item})" for item in expressions))


def _query_workload_history(
    cluster: Any,
    queue: str,
    cluster_name: str,
    window_hours: int,
) -> dict[str, dict[str, float]]:
    """Return sample-weighted historical GPU telemetry grouped by workload UID."""
    selector = _prometheus_selector(cluster, queue, cluster_name)
    uid = "label_resource_compute_sensecore_cn_workload_uid"
    window = f"{window_hours}h"
    util = f"lepton__ssp__gpu_util{{{selector}}}"
    used = f"lepton__ssp__gpu_memory_used__MiB{{{selector}}}"
    total = f"lepton__ssp__gpu_memory_total__MiB{{{selector}}}"
    power = f"lepton__ssp__gpu_power_usage{{{selector}}}"
    power_count = f"sum by ({uid}) (count_over_time({power}[{window}]))"
    compute_count = f"sum by ({uid}) (count_over_time({util}[{window}]))"
    memory_count = f"sum by ({uid}) (count_over_time({used}[{window}]))"
    expressions = [
        "label_replace("
        f"sum by ({uid}) (sum_over_time({util}[{window}])) / {compute_count},"
        f'"monitor_metric","{HISTORY_COMPUTE_UTIL}","__name__",".*")',
        "label_replace(100 * "
        f"sum by ({uid}) (sum_over_time({used}[{window}])) / "
        f"sum by ({uid}) (sum_over_time({total}[{window}])),"
        f'"monitor_metric","{HISTORY_MEMORY_UTIL}","__name__",".*")',
        "label_replace("
        f"{compute_count},"
        f'"monitor_metric","{HISTORY_COMPUTE_SAMPLES}","__name__",".*")',
        "label_replace("
        f"{memory_count},"
        f'"monitor_metric","{HISTORY_MEMORY_SAMPLES}","__name__",".*")',
    ]
    expressions.extend(
        [
            "label_replace("
            f"sum by ({uid}) (sum_over_time({power}[{window}])) / {power_count},"
            f'"monitor_metric","{HISTORY_POWER}","__name__",".*")',
            "label_replace("
            f"{power_count},"
            f'"monitor_metric","{HISTORY_POWER_SAMPLES}","__name__",".*")',
        ]
    )
    series = _query_prometheus(
        cluster, " or ".join(f"({item})" for item in expressions)
    )
    fields = {
        HISTORY_POWER: "gpu_power_avg_w",
        HISTORY_POWER_SAMPLES: "power_sample_count",
        HISTORY_COMPUTE_UTIL: "gpu_compute_util_avg_pct",
        HISTORY_MEMORY_UTIL: "gpu_memory_util_avg_pct",
        HISTORY_COMPUTE_SAMPLES: "compute_sample_count",
        HISTORY_MEMORY_SAMPLES: "memory_sample_count",
    }
    result: dict[str, dict[str, float]] = {}
    duplicates: set[tuple[str, str]] = set()
    for item in series:
        labels = item.get("metric") or {}
        workload_id = str(labels.get(uid) or "")
        field = fields.get(str(labels.get("monitor_metric") or ""))
        if not workload_id or field is None:
            continue
        key = (workload_id, field)
        if key in duplicates or field in result.get(workload_id, {}):
            duplicates.add(key)
            result.get(workload_id, {}).pop(field, None)
            continue
        try:
            value = float((item.get("value") or [None, None])[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(value) and value >= 0:
            result.setdefault(workload_id, {})[field] = (
                value if field == "gpu_power_avg_w" else round(value, 2)
            )
    return result


def _attach_telemetry(
    workloads: dict[str, dict[str, Any]],
    series: Iterable[dict[str, Any]],
    hostname_to_node: dict[str, str],
) -> list[str]:
    expected: dict[tuple[str, str, str], int] = {}
    for workload_id, workload in workloads.items():
        workload["gpus"] = []
        for placement in workload.get("placements") or []:
            count = int(placement.get("gpu") or 0)
            if count:
                key = (
                    workload_id,
                    str(placement["node"]),
                    str(placement.get("pod") or ""),
                )
                expected[key] = expected.get(key, 0) + count

    records: dict[tuple[tuple[str, str, str], str], dict[str, Any]] = {}
    ambiguous: set[tuple[str, str, str]] = set()
    conflicts: set[tuple[tuple[str, str, str], str, str]] = set()
    fields = {
        GPU_COMPUTE_UTIL: "gpu_compute_util_pct",
        GPU_MEMORY_UTIL: "gpu_memory_util_pct",
        GPU_POWER: "gpu_power_w",
    }
    for item in series:
        labels = item.get("metric") or {}
        workload_id = str(
            labels.get("label_resource_compute_sensecore_cn_workload_uid") or ""
        )
        node = hostname_to_node.get(str(labels.get("Hostname") or ""), "")
        pod = str(labels.get("exported_pod") or labels.get("pod") or "")
        pod_key = (workload_id, node, pod)
        if pod_key not in expected:
            continue
        uuid = str(labels.get("UUID") or "")
        device = str(labels.get("gpu") or labels.get("device") or "")
        identity = uuid or (f"device:{device}" if device else "")
        field = fields.get(str(labels.get("monitor_metric") or ""))
        if not identity or field is None:
            ambiguous.add(pod_key)
            continue
        try:
            value = float((item.get("value") or [None, None])[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not math.isfinite(value):
            continue
        record = records.setdefault(
            (pod_key, identity),
            {
                "node": node,
                "pod": pod,
                "device_index": device or None,
                "gpu_uuid": uuid or None,
                "gpu_compute_util_pct": None,
                "gpu_memory_util_pct": None,
                "gpu_power_w": None,
            },
        )
        conflict_key = (pod_key, identity, field)
        if conflict_key in conflicts:
            continue
        if record[field] is not None and record[field] != round(value, 2):
            conflicts.add(conflict_key)
            record[field] = None
        else:
            record[field] = round(value, 2)

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for (pod_key, _), value in records.items():
        grouped.setdefault(pod_key, []).append(value)
    for key, values in grouped.items():
        if len(values) > expected[key]:
            ambiguous.add(key)
    for key, values in grouped.items():
        if key not in ambiguous:
            workloads[key[0]]["gpus"].extend(
                sorted(
                    values,
                    key=lambda item: (item["node"], item.get("device_index") or ""),
                )
            )
    for workload in workloads.values():
        workload["gpus"] = [
            gpu
            for gpu in workload["gpus"]
            if any(gpu[f] is not None for f in fields.values())
        ]
    covered = sum(len(item["gpus"]) for item in workloads.values())
    allocated = sum(int(item.get("total_gpu") or 0) for item in workloads.values())
    warnings = []
    if conflicts:
        warnings.append(f"{len(conflicts)} 项设备读数冲突，已排除冲突指标。")
    if ambiguous:
        warnings.append(f"ignored {len(ambiguous)} ambiguous Pod telemetry mappings")
    if covered < allocated:
        warnings.append(
            f"per-GPU telemetry covered {covered}/{allocated} attributed GPUs"
        )
    return warnings


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (
        parsed.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None
        else parsed.astimezone(timezone.utc)
    )


def _iso_time(value: Any) -> str | None:
    parsed = _parse_time(value)
    return parsed.isoformat() if parsed else None


def _priority(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    normalized = str(value).strip().upper()
    if not normalized:
        return None
    return {"1": "NORMAL", "2": "HIGH", "3": "HIGHEST"}.get(normalized, normalized)


def _resource_priority(resource: dict[str, Any]) -> str | None:
    spec = resource.get("spec") or {}
    return _priority(spec.get("priority") if isinstance(spec, dict) else None)


def _workspace_resource_lifecycle(
    cluster: Any,
    *,
    api_prefix: str,
    resource_name: str,
    state: str = "RUNNING",
) -> tuple[list[dict[str, Any]], bool]:
    client = cluster.client
    base_path = client._get_base_path().rstrip("/")
    rows: list[dict[str, Any]] = []
    page_token: str | None = None
    seen_tokens: set[str] = set()
    seen_ids: set[str] = set()
    expected_total: int | None = None
    for _ in range(MAX_NODE_PAGES):
        response = client._make_signed_base_request(
            client.compute_base_endpoint,
            "GET",
            f"{api_prefix}{base_path}/{resource_name}",
            params={
                "page_size": 1000,
                **({"page_token": page_token} if page_token is not None else {}),
                "filter": f'state="{state}"',
            },
        )
        if not isinstance(response, dict):
            raise RuntimeError(f"{resource_name} lifecycle response must be an object")
        page = response.get(resource_name) or []
        if not isinstance(page, list) or any(
            not isinstance(item, dict) for item in page
        ):
            raise RuntimeError(
                f"{resource_name} lifecycle rows must be a list of objects"
            )
        for item in page:
            identity = str(item.get("uid") or item.get("id") or item.get("name") or "")
            if identity and identity in seen_ids:
                raise RuntimeError(
                    f"{resource_name} lifecycle pagination returned a duplicate"
                )
            if identity:
                seen_ids.add(identity)
        rows.extend(page)
        if len(rows) > MAX_PAGE_ITEMS:
            raise RuntimeError(
                f"{resource_name} lifecycle pagination exceeded the record limit"
            )
        page_total = _response_total(
            response, f"{resource_name} lifecycle", default=expected_total
        )
        if page_total is not None:
            if expected_total is not None and page_total != expected_total:
                raise RuntimeError(
                    f"{resource_name} lifecycle total_size changed during pagination"
                )
            expected_total = page_total
        next_token = response.get("next_page_token")
        if not page:
            if next_token not in (None, ""):
                raise RuntimeError(
                    f"{resource_name} lifecycle pagination continued after final page"
                )
            break
        if expected_total is not None and len(rows) >= expected_total:
            if next_token not in (None, ""):
                raise RuntimeError(
                    f"{resource_name} lifecycle pagination continued after total_size"
                )
            break
        if next_token in (None, ""):
            break
        if not isinstance(next_token, str) or not next_token.strip():
            raise RuntimeError(
                f"{resource_name} lifecycle response has invalid next_page_token"
            )
        if next_token in seen_tokens:
            raise RuntimeError(f"{resource_name} lifecycle pagination cursor repeated")
        seen_tokens.add(next_token)
        page_token = next_token
    else:
        raise RuntimeError(
            f"{resource_name} lifecycle pagination exceeded the page limit"
        )
    return rows, expected_total is None or expected_total <= len(rows)
