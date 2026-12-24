"""Queue-first inventory. Never infer physical capacity from visible hosts."""

from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import time
from uuid import uuid4

from . import clusterx as sdk
from .gateway import ClusterxGateway, GatewayTimeouts
from .capacity import cluster_inventory, outstanding
from .queues import read_spot
from .scheduling import dequeue_strategy
from .workspace import cpu_spot, lws_shapes


def pages(fetch, field):
    """Require complete, stable pages. A partial worker list would invent demand."""
    seen, cursors = set(), set()
    token = total = None
    for _ in range(sdk.MAX_NODE_PAGES):
        result = fetch(token)
        count = sdk._response_total(result, field, default=total)
        if total is not None and total != count:
            raise RuntimeError(f"{field} changed during collection")
        total = count
        rows = result.get(field) or []
        if not isinstance(rows, list):
            raise RuntimeError(f"invalid {field} response")
        for row in rows:
            identity = row.get("uid") or (
                row.get("name") if field == "workers" else None
            )
            if not identity or identity in seen or len(seen) >= sdk.MAX_PAGE_ITEMS:
                raise RuntimeError(f"invalid or duplicate {field} identity")
            seen.add(identity)
            yield row
        token = result.get("next_page_token")
        if not token:
            if total is not None and len(seen) != total:
                raise RuntimeError(f"incomplete {field}")
            return
        if not rows or token in cursors:
            raise RuntimeError(f"invalid {field} pagination")
        cursors.add(token)
    raise RuntimeError(f"too many {field} pages")


def quota(properties):
    if properties.get("type") != "ELASTIC":
        raise RuntimeError(
            "PT Monitor requires an ELASTIC queue. Check the configured queue."
        )
    resources = {}
    for item in properties.get("quota") or []:
        kind = item["resource_type"]
        if kind in resources:
            raise RuntimeError("ambiguous queue quota")
        values = {
            k: sdk._optional_number(item.get(k))
            for k in ("total", "allocated", "unallocated")
        }
        if None in values.values():
            raise RuntimeError("missing queue quota values")
        resources[kind] = {**values, "unit": item.get("unit")}
    if "DEVICE" not in resources:
        raise RuntimeError("GPU quota unavailable")
    return resources


def resource(spec):
    return dict(
        gpu=sdk._optional_number(spec.get("accelerate_device_count")),
        cpu=sdk._optional_resource_number(spec.get("cpu_count", spec.get("cpu"))),
        memory_gib=sdk._optional_resource_number(
            spec.get("memory_gib", spec.get("memory")), memory=True
        ),
    )


def placement(worker):
    host = worker.get("host_ip")
    node = (worker.get("node_info") or {}).get("name") or sdk._node_hostname(host)
    phase = worker.get("phase", "UNKNOWN")
    if not node or phase in {
        "FAILED",
        "SUCCEEDED",
        "TERMINATED",
        "COMPLETED",
        "STOPPED",
    }:
        return None
    fields = resource(worker.get("resource") or {})
    if fields["gpu"] is None:
        raise RuntimeError("assigned worker has no GPU count")
    return dict(node=node, host_ip=host, pod=worker["name"], phase=phase, **fields)


def normalize(cluster, raw, kind, state, now, workers=(), *, spot=False):
    spec = raw.get("spec") or {}
    props = raw.get("current_properties") or raw.get("properties") or {}
    owner = raw.get("ownership") or props.get("ownership") or {}
    status = raw.get("status") or {}
    created = sdk._parse_time(status.get("create_time") or raw.get("create_time"))
    tasks = (spec.get("vc_job") or {}).get("tasks") or spec.get("tasks") or []
    if not tasks:
        base = (
            (props.get("workload_properties") or {}).get("base_spec")
            or spec.get("resource_spec")
            or {}
        )
        tasks = [dict(resource_spec=base, replicas=spec.get("replicas", 1))]
    shapes = [
        (int(t.get("replicas", 1)), resource(t.get("resource_spec") or {}))
        for t in tasks
    ]
    if spot:
        # The CPU-only flavor omits the accelerator count entirely.
        spot_props = (
            props.get("workload_properties") or raw["properties"]["workload_properties"]
        )
        shapes = [(1, dict(resource(spot_props["base_spec"]), gpu=0))]
    elif kind == "air" and "lws" in spec:
        shapes = lws_shapes(spec.get("lws") or {}, resource)

    def requested_total(key):
        if not shapes or any(s[key] is None for _, s in shapes):
            return None
        return sum(n * s[key] for n, s in shapes)

    requested = requested_total("gpu")
    places = [p for w in workers if (p := placement(w))]
    if kind != "trainingJob" and state == "RUNNING" and requested is not None:
        # AID exposes the instance specification directly. AIR may expose only
        # aggregate replicas, so do not assign a guessed per-host placement.
        # AID host_ip is a container address. Resolve a physical host only
        # from a unique UID/pod telemetry match, never from the container IP.
        allocated = requested
    else:
        allocated = sum(p["gpu"] for p in places)
    gap = max(0, requested - allocated) if requested is not None else None
    waiting = state == "PENDING" and (spot or gap is None or gap > 0)
    stage = (
        ("PARTIAL" if allocated else "WAITING")
        if waiting
        else (
            "STARTING"
            if state == "PENDING" or any(p["phase"] != "RUNNING" for p in places)
            else "RUNNING"
        )
    )
    if state == "TERMINATING":
        stage = "TERMINATING"
    uid = raw["uid"]
    name = raw["name"]
    return dict(
        workload_id=uid,
        workload_uid=uid,
        type=kind,
        cpu_spot=spot,
        resource_name=name,
        workload_name=raw.get("display_name") or name,
        user=str(owner.get("creator_name") or "unknown").strip().lower() or "unknown",
        console_url=sdk._workload_console_url(
            cluster, kind, resource_id=raw.get("id"), resource_name=name
        ),
        status=state,
        stage=stage,
        priority=sdk._resource_priority(raw)
        or sdk._priority((props.get("workload_properties") or {}).get("priority")),
        create_time=created.isoformat() if created else None,
        resource_create_time=created.isoformat() if created else None,
        start_time=sdk._iso_time(status.get("start_time")),
        queue_age_seconds=max(0, (now - created).total_seconds())
        if created and state == "PENDING"
        else None,
        queue_transition_time=sdk._iso_time(status.get("update_time")),
        queue_key="spot" if spot else "elastic",
        # Keep one request per role. A partial allocation is not a task specification.
        training_requests=[
            dict(
                shape,
                machine_types=(task.get("resource_spec") or {}).get("machine_types")
                or [],
            )
            for task, (count, shape) in zip(tasks, shapes)
            if count > 0
        ]
        if kind == "trainingJob"
        else [],
        requested_cpu=requested_total("cpu"),
        requested_memory_gib=requested_total("memory_gib"),
        replicas=(spec.get("lws") or {}).get("replicas", spec.get("replicas"))
        if kind == "air"
        else None,
        replica_size=((spec.get("lws") or {}).get("leader_worker_template") or {}).get(
            "size"
        )
        if kind == "air"
        else None,
        requested_gpu=requested,
        total_gpu=allocated,
        waiting_gpu=gap if waiting else 0,
        worker_gpu=(
            shapes[0][1]["gpu"]
            if waiting
            and kind == "trainingJob"
            and shapes
            and all(s == shapes[0][1] for n, s in shapes)
            and all(p["gpu"] == shapes[0][1]["gpu"] for p in places)
            else None
        ),
        waiting_cpu=outstanding(shapes, places, "cpu") if waiting else None,
        waiting_memory_gib=outstanding(shapes, places, "memory_gib")
        if waiting
        else None,
        total_cpu=requested_total("cpu")
        if spot or (kind in ("aid", "air") and state == "RUNNING")
        else sdk._resource_total(places, "cpu"),
        total_memory_gib=requested_total("memory_gib")
        if spot or (kind in ("aid", "air") and state == "RUNNING")
        else sdk._resource_total(places, "memory_gib"),
        resource_basis="attributed" if places else "requested",
        placements=places,
        gpus=[],
        worker_phases=dict(Counter(w.get("phase", "UNKNOWN") for w in workers)),
    )


def scoped(raw, qid, name):
    candidates = set()
    spec = raw.get("spec") or {}
    for part in [
        raw,
        spec,
        spec.get("vc_job"),
        spec.get("cluster"),
        *(
            (raw.get(key) or {}).get("workload_properties")
            for key in ("current_properties", "properties")
        ),
    ]:
        if not isinstance(part, dict):
            continue
        for key in ("queue_id", "queue"):
            val = part.get(key)
            if isinstance(val, dict):
                val = val.get("id") or val.get("name")
            if val:
                candidates.add(val)
    match = candidates.intersection({qid, name})
    if not candidates or (match and candidates - {qid, name}):
        return None
    return bool(match)


class ElasticCollector:
    def __init__(self, cluster, queue, cluster_name):
        self.cluster, self.queue, self.cluster_name = cluster, queue, cluster_name
        self.gateway = ClusterxGateway(cluster)
        self.pool_gateway = ClusterxGateway(
            cluster, timeouts=GatewayTimeouts(connect=2, read=6, retries=0)
        )
        self.history = {}
        self.history_time = None
        self.window = None
        self.last_stages = {}

    def get_realtime_log(self, resource_name, worker, lines):
        return self.gateway.realtime_log(resource_name, worker, lines)

    def collect(
        self,
        *,
        telemetry_minutes=5,
        historical_window_hours=24,
        historical_refresh_minutes=5,
        deadline_seconds=90,
    ):
        started = time.monotonic()
        now = datetime.now(timezone.utc)
        cluster = self.cluster
        client = cluster.client
        qid = cluster._get_queue_id(self.queue)

        def read(name, fn):
            if time.monotonic() - started > deadline_seconds:
                raise TimeoutError("elastic collection deadline exceeded")
            return self.gateway._call(name, fn)

        props = read("queue", lambda: client._make_management_request("GET", qid))[
            "properties"
        ]
        resources = quota(props)
        records, warnings = {}, []
        spot_ids = set()
        spot_complete = True
        complete = True
        for state in ("PENDING", "RUNNING", "TERMINATING"):

            def jobs(token):
                return read(
                    "jobs",
                    lambda: sdk._list_training_jobs_page(cluster, qid, state, token),
                )

            for raw in pages(jobs, "training_jobs"):
                if scoped(raw, qid, self.queue) is not True:
                    complete = False
                    continue
                records[raw["uid"]] = (raw, "trainingJob", state, False)
            # Only training workers expose the remaining placements during teardown.
            if state == "TERMINATING":
                continue
            for kind, prefix in (("aid", "/aid/v1"), ("air", "/air/data/v1")):
                try:
                    rows, ok = read(
                        kind,
                        lambda: sdk._workspace_resource_lifecycle(
                            cluster,
                            api_prefix=prefix,
                            resource_name=kind + "s",
                            state=state,
                        ),
                    )
                except Exception:
                    rows, ok = [], False
                    warnings.append(
                        ("开发机" if kind == "aid" else "推理部署")
                        + "列表暂不可用，相关统计不完整。"
                    )
                complete &= ok
                if kind == "aid":
                    spot_complete &= ok
                for raw in rows:
                    match = scoped(raw, qid, self.queue)
                    if (
                        kind == "aid"
                        and match is False
                        and cpu_spot(raw, qid, client._get_base_path())
                    ):
                        for prop in ("current_properties", "properties"):
                            work = (raw.get(prop) or {}).get(
                                "workload_properties"
                            ) or {}
                            ref = work.get("queue")
                            if ref:
                                spot_ids.add(ref["id"])
                        if raw.get("uid"):
                            records[raw["uid"]] = (raw, kind, state, True)
                        else:
                            spot_complete = False
                            warnings.append("闲时开发机缺少标识，本次统计可能不完整。")
                    elif match is None or not raw.get("uid"):
                        complete = False
                    elif match:
                        records[raw["uid"]] = (raw, kind, state, False)

        def assemble(entry):
            raw, kind, state, spot = entry
            workers = []
            if kind == "trainingJob":

                def fetch(token):
                    return read(
                        "workers",
                        lambda: client.list_training_job_workers(
                            raw["name"],
                            page_size=100,
                            **({"page_token": token} if token else {}),
                        ),
                    )

                workers = list(pages(fetch, "workers"))
            return normalize(cluster, raw, kind, state, now, workers, spot=spot)

        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = [
                row
                for row in pool.map(assemble, records.values())
                if row["stage"] != "TERMINATING" or row["total_gpu"] > 0
            ]
        # Creation time is a valid fallback only on the first pending episode.
        current = {}
        for row in rows:
            uid = row["workload_uid"]
            older = self.last_stages.get(uid)
            since = None
            if row["status"] == "PENDING" and older:
                since = now if older[0] != "PENDING" else older[1]
                if since:
                    row["queue_age_seconds"] = max(0, (now - since).total_seconds())
                    row["queue_transition_time"] = since.isoformat()
            current[uid] = (row["status"], since)
        by_id = {w["workload_uid"]: w for w in rows}
        assigned = sum(w["total_gpu"] for w in rows)
        if resources["DEVICE"]["allocated"] != assigned:
            complete = False
            warnings.append(
                f"队列已分配 {resources['DEVICE']['allocated']} 卡，任务明细可归属 {assigned} 卡。"
            )
        if any(
            w["requested_gpu"] is None
            or w["user"] == "unknown"
            or (w["status"] == "RUNNING" and w["requested_gpu"] > w["total_gpu"])
            for w in rows
            if not w["cpu_spot"]
        ):
            complete = False
        if not complete:
            warnings.append("任务归属或资源明细不完整，暂停跨组协调提醒。")
        try:
            series = self.gateway.query_gpu_telemetry(
                self.queue, self.cluster_name, telemetry_minutes
            )
            telemetry = True
        except Exception:
            series, telemetry = [], False
            warnings.append("GPU 遥测暂不可用")
        host_map = {}
        observed = defaultdict(set)
        for item in series:
            m = item.get("metric", {})
            uid = m.get("label_resource_compute_sensecore_cn_workload_uid")
            host, pod = m.get("Hostname"), m.get("exported_pod") or m.get("pod")
            if uid and host and pod:
                observed[uid].add((host, pod))
        for w in rows:
            hosts = observed[w["workload_uid"]]
            if (
                w["type"] == "aid"
                and not w["cpu_spot"]
                and w["status"] == "RUNNING"
                and len(hosts) == 1
            ):
                host, pod = next(iter(hosts))
                w["placements"] = [
                    dict(
                        node=host,
                        pod=pod,
                        phase="RUNNING",
                        gpu=w["total_gpu"],
                        cpu=w["total_cpu"],
                        memory_gib=w["total_memory_gib"],
                    )
                ]
                host_map.setdefault(host, host)
                w["placements"][0]["node"] = host_map[host]
            else:
                for p in w["placements"]:
                    host = sdk._node_hostname(p["host_ip"])
                    if host:
                        host_map.setdefault(host, p["node"])
                        p["node"] = host_map[host]
        warnings.extend(sdk._attach_telemetry(by_id, series, host_map))
        if (
            not self.history_time
            or self.window != historical_window_hours
            or (now - self.history_time).total_seconds()
            >= historical_refresh_minutes * 60
        ):
            try:
                self.history = self.gateway.query_workload_history(
                    self.queue, self.cluster_name, historical_window_hours
                )
                self.history_time, self.window = now, historical_window_hours
            except Exception:
                self.history, self.history_time = {}, None
                warnings.append("历史数据暂不可用，低利用率判断已暂停。")
        for uid, w in by_id.items():
            values = self.history.get(uid, {})
            w["historical_telemetry"] = dict(
                values,
                window_hours=historical_window_hours,
                fetched_at=self.history_time.isoformat() if self.history_time else None,
                collection_status="available" if values else "unavailable",
            )
        # Optional read is bounded across all pages. Failure must never block
        # the core queue, and a previous pool sample must not leak into this one.
        spot_quota = None
        workspace = (props.get("workspace") or {}).get("id")
        if workspace and time.monotonic() - started < deadline_seconds - 9:
            try:
                spot_quota = self.pool_gateway._call(
                    "spot", lambda: read_spot(client, qid, workspace, spot_ids)
                )
            except Exception:
                spot_quota = None
            if not spot_quota:
                warnings.append("闲时队列配额暂不可用，开发机申请量仍单独统计。")
        pool = None
        if time.monotonic() - started < deadline_seconds - 9:
            try:
                pool = self.pool_gateway._call(
                    "pool", lambda: cluster_inventory(client, qid, props, pages)
                )
            except Exception:
                pool = None
        self.last_stages = current
        return dict(
            schema_version=3,
            queue_mode="elastic",
            dequeue_strategy=dequeue_strategy(props),
            cluster=self.cluster_name,
            queue=self.queue,
            snapshot_id=uuid4().hex,
            generated_at=now.isoformat(),
            nodes=[],
            warnings=warnings,
            resources=resources,
            shared_pool=pool,
            spot_quota=spot_quota,
            spot_complete=spot_complete,
            pending_complete=complete,
            workloads=rows,
            pending_workloads=[],
            telemetry_available=telemetry,
            telemetry_window_minutes=telemetry_minutes,
            historical_telemetry_status="available"
            if self.history_time
            else "unavailable",
        )
