#!/usr/bin/env python3
"""Thin read-only client for a configured Clusterx monitoring service."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import requests

try:
    from . import pt, output
    from .version import VERSION
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import pt, output
    from version import VERSION


DEFAULT_ENDPOINT = "http://127.0.0.1:8765"
ENDPOINT_ENV = "CLUSTERX_MONITOR_URL"
USER_ENV = "CLUSTERX_USER"
EXIT_USAGE = 2
EXIT_UNAVAILABLE = 3
EXIT_FAIL_ON = 4


class ApiError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _configured_endpoint() -> str:
    """Resolve the shared endpoint from the process environment.

    The environment is intentionally the team-wide configuration boundary:
    dev-env can inject one monitor URL for every development machine, while
    the loopback address remains a backwards-compatible local default.
    """
    return os.environ.get(ENDPOINT_ENV, "").strip() or DEFAULT_ENDPOINT


def _configured_user(explicit: str | None) -> str | None:
    """Resolve an explicitly supplied Clusterx identity without using $USER."""
    if explicit is not None and explicit.strip():
        return explicit.strip()
    configured = os.environ.get(USER_ENV, "").strip()
    return configured or None


def _url(endpoint: str, path: str) -> str:
    return endpoint.rstrip("/") + path


def _request(endpoint: str, method: str, path: str, **kwargs: Any) -> Any:
    try:
        response = requests.request(
            method,
            _url(endpoint, path),
            timeout=(5, 20),
            proxies={"http": "", "https": ""},
            **kwargs,
        )
    except requests.RequestException as error:
        raise ApiError("连接失败或超时") from error
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = response.text
        raise ApiError(
            f"HTTP {response.status_code}: {detail}", status=response.status_code
        )
    try:
        return response.json()
    except ValueError as error:
        raise ApiError("monitor returned invalid JSON") from error


def _snapshot(endpoint: str, snapshot_id: str) -> dict[str, Any]:
    suffix = "latest" if snapshot_id == "latest" else snapshot_id
    from urllib.parse import quote

    return _request(endpoint, "GET", "/api/v1/snapshots/" + quote(suffix, safe=""))


def _filter_rows(
    rows: list[dict[str, Any]], args: argparse.Namespace
) -> list[dict[str, Any]]:
    result = rows
    for field in ("user", "group", "status", "type", "priority", "stage", "queue"):
        value = getattr(args, field, None)
        if value:
            allowed = {item.strip().lower() for item in value.split(",")}
            result = [
                row
                for row in result
                if str(row.get("queue_key" if field == "queue" else field)).lower()
                in allowed
            ]
    node = getattr(args, "node", None)
    if node:
        allowed = {item.strip().lower() for item in node.split(",")}
        result = [
            row
            for row in result
            if any(
                str(n).lower() in allowed
                for n in [
                    row.get("node"),
                    *[p.get("node") for p in row.get("placements", [])],
                ]
            )
        ]
    workload = getattr(args, "workload", None)
    if workload:
        allowed = {item.strip().lower() for item in workload.split(",")}
        result = [
            row
            for row in result
            if str(row.get("workload_id")).lower() in allowed
            or str(row.get("workload_name")).lower() in allowed
        ]
    if getattr(args, "violations_only", False):
        result = [
            row
            for row in result
            if any(
                item.get("status") == "violation"
                for item in row.get("policy_findings", [])
            )
            or row.get("status") == "violation"
            or row.get("policy_status") == "violation"
            or row.get("severity") == "error"
            or row.get("limit_violation")
            or row.get("issues")
            or (row.get("usage") or {}).get("violations")
        ]
    facets = {
        "finding_category": "finding_categories",
        "finding_code": "finding_codes",
        "tag": "finding_tags",
    }
    for argument, field in facets.items():
        value = getattr(args, argument, None)
        if not value:
            continue
        allowed = {item.strip().lower() for item in value.split(",") if item.strip()}
        result = [
            row
            for row in result
            if allowed.intersection(str(item).lower() for item in row.get(field, []))
        ]
    return result


def _emit(payload: Any, args: argparse.Namespace, *, jsonl: bool = False) -> None:
    if args.format == "json" or jsonl:
        text = (
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":") if jsonl else None,
                indent=None if jsonl else 2,
            )
            + "\n"
        )
    else:
        text = output.render(payload, no_color=args.no_color)
    if args.out:
        if jsonl:
            with Path(args.out).open("a", encoding="utf-8") as stream:
                stream.write(text)
        else:
            Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def _has_failure(
    payload: Any, condition: str | None, *, snapshot: dict[str, Any] | None = None
) -> bool:
    if not condition:
        return False
    if condition == "stale":
        if snapshot is not None:
            return bool((snapshot.get("freshness") or {}).get("stale"))
        if isinstance(payload, dict):
            freshness = payload.get("freshness") or payload.get("snapshot") or {}
            return bool(freshness.get("stale"))
        return False
    if isinstance(payload, dict) and payload.get("task"):
        payload = [payload["task"]]
    rows = (
        payload
        if isinstance(payload, list)
        else payload.get("alerts", [])
        if isinstance(payload, dict)
        else []
    )
    return any(
        any(
            item.get("status") == "violation" for item in row.get("policy_findings", [])
        )
        or row.get("status") == "violation"
        or row.get("policy_status") == "violation"
        or row.get("severity") == "error"
        or row.get("limit_violation")
        or row.get("issues")
        or (row.get("usage") or {}).get("violations")
        for row in rows
    )


def _add_output_options(
    parser: argparse.ArgumentParser,
    *,
    snapshot: bool = True,
    fail_on: tuple[str, ...] = (),
) -> None:
    if snapshot:
        parser.add_argument("--snapshot", default="latest")
    parser.add_argument("--format", choices=("table", "json"), default="table")
    parser.add_argument("--out")
    parser.add_argument("--no-color", action="store_true")
    if fail_on:
        parser.add_argument("--fail-on", choices=fail_on)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default=_configured_endpoint(),
        help="Monitor origin (CLUSTERX_MONITOR_URL)",
    )
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in (
        "status",
        "policy",
        "overview",
        "pool",
        "queues",
        "me",
        "groups",
        "users",
        "tasks",
        "pending",
        "alerts",
        "nodes",
        "diagnose",
        "usage",
    ):
        child = sub.add_parser(
            command, aliases=["workloads"] if command == "tasks" else []
        )
        snapshot = command not in {"policy", "status", "usage", "me"}
        fail = (
            ("stale",)
            if command in ("nodes", "queues", "pool", "status")
            else ("violation", "stale")
            if snapshot or command == "me"
            else ()
        )
        _add_output_options(child, snapshot=snapshot, fail_on=fail)
        if command == "diagnose":
            child.add_argument("job_id")
        if command in ("tasks", "pending", "alerts", "users", "nodes", "me", "usage"):
            owner = child.add_mutually_exclusive_group()
            owner.add_argument("--user", help="Explicit Clusterx account")
            if command not in ("nodes", "me"):
                owner.add_argument(
                    "--mine", action="store_true", help="Use CLUSTERX_USER"
                )
            if command == "usage":
                owner.add_argument("--group")
            elif command != "me":
                child.add_argument("--group")
        if command == "groups":
            child.add_argument("--group")
        if command in ("groups", "users", "tasks", "pending", "alerts"):
            child.add_argument("--violations-only", action="store_true")
        if command in ("tasks", "alerts", "pending"):
            for flag in ("finding-category", "finding-code", "tag", "workload"):
                child.add_argument("--" + flag)
        if command in ("tasks", "pending", "nodes"):
            child.add_argument("--node")
        if command in ("tasks", "pending"):
            for flag in ("priority", "stage", "status"):
                child.add_argument("--" + flag)
        if command in ("tasks", "pending", "usage"):
            child.add_argument("--type", choices=(*pt.KINDS, *pt.KINDS.values()))
            child.add_argument(
                "--queue",
                choices=("elastic", "spot"),
                default="elastic" if command == "usage" else None,
            )
        if command == "usage":
            period = child.add_mutually_exclusive_group()
            period.add_argument("--hours", type=int)
            period.add_argument("--days", type=int)
    for command in ("capacity", "plan", "availability"):
        child = sub.add_parser(command)
        _add_output_options(child, snapshot=False)
        if command != "capacity":
            child.add_argument("--nodes", type=int, required=True)
            child.add_argument("--gpus-per-node", type=int, required=True)
        if command == "availability":
            child.add_argument("--days", type=int, default=7)
        if command == "plan":
            child.add_argument("--user")
    watch = sub.add_parser("watch")
    watch.add_argument(
        "--view",
        choices=(
            "overview",
            "users",
            "groups",
            "nodes",
            "tasks",
            "pending",
            "alerts",
            "queues",
            "pool",
        ),
        default="alerts",
    )
    watch.add_argument("--count", type=int)
    watch.add_argument("--format", choices=("table", "json", "jsonl"), default="jsonl")
    watch.add_argument("--out")
    watch.add_argument("--no-color", action="store_true")
    watch.add_argument("--fail-on", choices=("violation", "stale"))
    return parser


def _history(endpoint, end, hours, queue, kind, user=None, group=None):
    return _request(
        endpoint,
        "GET",
        "/api/v1/resource-usage",
        params={
            "start": end - hours * 3600,
            "end": end,
            "fleet": queue,
            "kind": kind,
            "scope": "user" if user else "group" if group else "queue",
            "name": user or group or "",
        },
    )


def _personal(endpoint, board, user):
    result = pt.member(board, user)
    spot = board["queues"]["spot"]
    limit = room = None
    try:
        policy = _request(endpoint, "GET", "/api/v1/policy")
        if policy.get("valid") or policy.get("using_last_known_good"):
            limit = policy["policy"]["development"]["max_instances_per_user"]
        if (
            limit is not None
            and spot.get("fits") is not None
            and not board["freshness"]["stale"]
            and all(q["complete"] for q in board["queues"].values())
        ):
            room = min(
                spot["fits"], max(0, limit - result["member"]["usage"]["machines"])
            )
    except (ApiError, KeyError, TypeError, AttributeError):
        pass
    result["development"] = dict(
        instance_limit=limit,
        queue_fits=spot.get("fits"),
        additional_standard_machines=room,
    )
    end = int(time.time())
    result["history"] = {}
    for hours in (24, 168):
        period = result["history"][f"{hours // 24}d"] = {}
        for queue in ("elastic", "spot"):
            try:
                report = _history(endpoint, end, hours, queue, "all", user)
                period[queue] = {
                    k: report.get(k)
                    for k in (
                        "hours",
                        "average",
                        "peak",
                        "covered_seconds",
                        "partial_samples",
                        "first",
                        "since",
                    )
                }
            except ApiError:
                period[queue] = {"unavailable": True}
    return result


def _select_view(snapshot, command, args):
    if command == "nodes":
        rows = [
            {
                "workload_id": w["workload_id"],
                "user": w["user"],
                "group": w["group"],
                **placement,
            }
            for w in snapshot["workloads"] + snapshot["pending_workloads"]
            for placement in w.get("placements", [])
        ]
        return _filter_rows(rows, args)
    d = pt.prepare(snapshot)
    if "tasks" not in d:
        d["tasks"] = d["workloads"] + d["pending_workloads"]
    if command == "overview":
        return pt.overview(d)
    if command == "queues":
        return {**pt.metadata(d), "queues": d["queues"]}
    if command == "pool":
        return {**pt.metadata(d), "pool": d["capacity"].get("pool")}
    if command == "me":
        return _personal(args.endpoint, d, args.user)
    if command == "diagnose":
        return pt.diagnosis(d, pt.resolve_task(d, args.job_id))
    if command == "groups":
        rows = list(pt.groups(d))
    elif command == "users":
        rows = d["users"]
    elif command == "alerts":
        rows = pt.alerts(d, getattr(args, "user", None), getattr(args, "group", None))
        # A group advisory remains relevant even without a task owner.
        args = argparse.Namespace(**{**vars(args), "user": None})
    else:
        rows = d["tasks"]
        if command == "pending":
            rows = [
                {**t, "reason": pt.diagnosis(d, t)["reason"]}
                for t in rows
                if t["stage"] in pt.PENDING
            ]
    return _filter_rows(rows, args)


def _fetch(args):
    # Full snapshots are only needed for pinned observations, workers and finding facets.
    if (
        args.command == "nodes"
        or getattr(args, "snapshot", "latest") != "latest"
        or getattr(args, "violations_only", False)
        or getattr(args, "fail_on", None) == "violation"
        or any(
            getattr(args, k, None)
            for k in ("finding_category", "finding_code", "tag", "status", "node")
        )
    ):
        return _snapshot(args.endpoint, args.snapshot)
    return _request(args.endpoint, "GET", "/api/v1/dashboard")


def _run_watch(args: argparse.Namespace) -> int:
    emitted = 0
    backoff = 0.5
    while args.count is None or emitted < args.count:
        try:
            with requests.get(
                _url(args.endpoint, "/api/v1/events"),
                stream=True,
                timeout=(5, 90),
                proxies={"http": "", "https": ""},
            ) as response:
                if response.status_code >= 400:
                    raise ApiError(
                        f"HTTP {response.status_code}", status=response.status_code
                    )
                backoff = 0.5
                for line in response.iter_lines(decode_unicode=True):
                    if not line or not line.startswith("data: "):
                        continue
                    try:
                        event = json.loads(line[6:])
                        if (
                            isinstance(event, dict)
                            and "failed" in event
                            and "snapshot_id" not in event
                        ):
                            continue
                        snapshot_id = str(event["snapshot_id"])
                    except (ValueError, TypeError, KeyError) as error:
                        raise ApiError(
                            "monitor returned malformed SSE event"
                        ) from error
                    snapshot = _snapshot(args.endpoint, snapshot_id)
                    payload = _select_view(snapshot, args.view, args)
                    _emit(payload, args, jsonl=args.format == "jsonl")
                    emitted += 1
                    if _has_failure(payload, args.fail_on, snapshot=snapshot):
                        return EXIT_FAIL_ON
                    if args.count is not None and emitted >= args.count:
                        return 0
        except ApiError:
            raise
        except requests.RequestException:
            if args.count is not None and emitted >= args.count:
                return 0
            time.sleep(backoff)
            backoff = min(8.0, backoff * 2)
    return 0


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    source_snapshot: dict[str, Any] | None = None
    try:
        if args.command == "watch":
            if args.count is not None and args.count <= 0:
                parser.error("--count must be positive")
            return _run_watch(args)
        if args.command == "capacity":
            payload = _request(args.endpoint, "GET", "/api/v1/capacity")
        elif args.command == "pool" and args.snapshot == "latest":
            payload = _request(args.endpoint, "GET", "/api/v1/pool")
            payload["freshness"] = {"stale": False}
        elif args.command in ("plan", "availability"):
            if not 1 <= args.nodes <= 5000 or not 1 <= args.gpus_per_node <= 1024:
                parser.error("节点数量或每节点 GPU 数无效")
            request = dict(gpu=args.gpus_per_node, nodes=args.nodes)
            if args.command == "plan":
                payload = _request(
                    args.endpoint,
                    "POST",
                    "/api/v1/planning/estimate",
                    json=dict(**request, user=_configured_user(args.user)),
                )
            else:
                if not 1 <= args.days <= 30:
                    parser.error("统计范围应为 1 到 30 天")
                payload = _request(
                    args.endpoint,
                    "GET",
                    "/api/v1/planning/history",
                    params=dict(**request, days=args.days),
                )
        elif args.command == "status":
            payload = _request(args.endpoint, "GET", "/api/v1/status")
        elif args.command == "policy":
            payload = _request(args.endpoint, "GET", "/api/v1/policy")
        else:
            if args.command == "me" or getattr(args, "mine", False):
                args.user = _configured_user(getattr(args, "user", None))
                if not args.user:
                    parser.error("请设置 CLUSTERX_USER 或显式指定 --user")
            if getattr(args, "user", None) is not None:
                args.user = args.user.strip().lower()
                if not args.user:
                    parser.error("账号不能为空")
            if getattr(args, "group", None) is not None and not args.group.strip():
                parser.error("分组不能为空")
            if getattr(args, "type", None):
                args.type = pt.KINDS.get(args.type, args.type)
                if args.queue == "spot" and args.type != "aid":
                    parser.error("闲时队列仅支持开发机")
            if args.command == "usage":
                hours = (
                    args.days * 24
                    if args.days is not None
                    else args.hours
                    if args.hours is not None
                    else 24
                )
                if not 1 <= hours <= 744:
                    parser.error("统计范围应为 1 小时到 31 天")
                payload = _history(
                    args.endpoint,
                    int(time.time()),
                    hours,
                    args.queue,
                    args.type or "all",
                    args.user,
                    args.group,
                )
            else:
                source_snapshot = _fetch(args)
                payload = _select_view(source_snapshot, args.command, args)
                if source_snapshot.get("freshness", {}).get("stale"):
                    print("警告：采样已过期，仅供回顾。", file=sys.stderr)
        _emit(payload, args)
        return (
            EXIT_FAIL_ON
            if _has_failure(
                payload, getattr(args, "fail_on", None), snapshot=source_snapshot
            )
            else 0
        )
    except KeyboardInterrupt:
        return 130
    except ValueError as error:
        print(f"monitor: {error}", file=sys.stderr)
        return EXIT_USAGE
    except (KeyError, TypeError, AttributeError):
        print("Monitor 响应格式异常，请核对 v6 接口和服务状态", file=sys.stderr)
        return EXIT_UNAVAILABLE
    except ApiError as error:
        if error.status in (400, 410, 422):
            print(f"monitor input rejected: {error}", file=sys.stderr)
            return EXIT_USAGE
        print(f"monitor service unavailable: {error}", file=sys.stderr)
        return EXIT_UNAVAILABLE


if __name__ == "__main__":
    raise SystemExit(main())
