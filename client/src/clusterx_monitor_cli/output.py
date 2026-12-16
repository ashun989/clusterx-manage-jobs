"""Human-readable views. JSON output preserves the complete API objects."""

from __future__ import annotations
from typing import Any
import json

if __package__:
    from . import pt
else:
    import pt


def _scalar(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, dict):
        if "gpu_power_total_w" in value:
            power = value.get("gpu_power_total_w")
            util = value.get("gpu_compute_util_avg_pct")
            allocated = value.get("allocated_gpu_count", 0)
            return (
                f"util={util if util is not None else '-'}% "
                f"power={power if power is not None else '-'}W "
                f"coverage compute={value.get('compute_reported_gpu_count', 0)}/{allocated} "
                f"memory={value.get('memory_reported_gpu_count', 0)}/{allocated} "
                f"power={value.get('power_reported_gpu_count', 0)}/{allocated}"
            )
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, list):
        return ", ".join(map(str, value))
    return str(value)


def _table_scalar(key: str, value: Any) -> str:
    if key in {"gpu_quota", "cpu_quota", "memory_quota_gib"} and value is None:
        return "不限"
    if key == "pending_pressure" and isinstance(value, dict):
        return (
            f"{value.get('state', 'unknown')} "
            f"({value.get('eligible_jobs', 0)}/{value.get('min_jobs', 0)} 个, "
            f">={value.get('min_wait_minutes', 0)} 分钟)"
        )
    return _scalar(value)


def _render_table(payload: Any, *, no_color: bool = False) -> str:
    try:
        from rich.console import Console
        from rich.table import Table
    except ImportError:
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    import io

    console = Console(
        file=io.StringIO(),
        markup=False,
        highlight=False,
        record=True,
        force_terminal=not no_color,
        color_system=None if no_color else "auto",
    )
    if isinstance(payload, dict):
        table = Table(show_header=False)
        table.add_column("Key", style="cyan")
        table.add_column("Value", overflow="fold")
        for key, value in payload.items():
            table.add_row(str(key), _scalar(value))
    else:
        rows = list(payload or [])
        if not rows:
            return "No matching rows.\n"
        keys = list(dict.fromkeys(k for r in rows for k in r))
        table = Table()
        for key in keys:
            table.add_column(key, overflow="fold")
        for row in rows:
            table.add_row(*[_table_scalar(key, row.get(key)) for key in keys])
    console.print(table)
    return console.export_text(styles=not no_color)


def _readable(payload):
    """Keep terminal summaries narrow. JSON always preserves the full payload."""
    if isinstance(payload, list):
        if not payload:
            return payload
        first = payload[0]
        if "subject_type" in first:
            keys = ("severity", "user", "group", "workload_name", "message")
        elif "workload_id" in first and "stage" in first:
            keys = (
                "workload_name",
                "queue_key",
                "type",
                "user",
                "stage",
                "total_gpu",
                "waiting_gpu",
                "total_cpu",
                "total_memory_gib",
                "reason",
            )
        elif "gpu_quota" in first:
            keys = (
                "group",
                "gpu_quota",
                "allocated_gpu",
                "remaining_gpu",
                "over_gpu",
                "waiting_gpu",
                "status",
            )
        elif "usage" in first:
            return [
                {
                    **{
                        k: r[k]
                        for k in ("user", "group", "allocated_gpu", "waiting_gpu")
                    },
                    **{
                        k: r["usage"][k]
                        for k in ("machines", "spot_cpu", "spot_memory", "violations")
                    },
                }
                for r in payload
            ]
        else:
            return payload
        keys = [k for k in keys if any(k in t for t in payload)]
        labels = {
            "severity": "级别",
            "user": "成员",
            "group": "组",
            "workload_name": "任务",
            "message": "说明",
            "queue_key": "队列",
            "type": "类型",
            "stage": "阶段",
            "total_gpu": "卡",
            "waiting_gpu": "待分配",
            "total_cpu": "核",
            "total_memory_gib": "GiB",
            "reason": "排队分析",
            "gpu_quota": "软配额",
            "allocated_gpu": "已用",
            "remaining_gpu": "余量",
            "over_gpu": "共享",
            "status": "状态",
        }
        return [{labels.get(k, k): r.get(k) for k in keys} for r in payload]
    if "checks" in payload and "tier" in payload:
        return {
            "采样": payload["generated_at"],
            "申请": f"{payload['nodes']} 节点 × {payload['tier']['gpu']} 卡",
            "合计": f"{payload['gpu']} 卡 · {payload['cpu']} 核 · {payload['memory_gib']} GiB",
            "估算": {True: "条件满足，未预留", False: "存在缺口", None: "数据不足"}[
                payload["fits"]
            ],
            "资源缺口": {x["resource"]: x["shortfall"] for x in payload["checks"]},
            "组内预估": payload["group"],
            "其他组合": payload["alternatives"],
            "参数": payload["flags"],
        }
    if "tiers" in payload and "standard_gpu" in payload and "pool" not in payload:
        return [
            {
                "每节点 GPU": t["gpu"],
                "CPU": t["cpu"],
                "GiB": t["memory_gib"],
                "队列可容纳": t["queue_nodes"],
                "共享池可用": t["pool_nodes"],
                "综合节点数": t["fits"],
                "限制": ",".join(t["limits"]),
            }
            for t in payload["tiers"]
        ]
    if "rate" in payload and "cells" in payload:
        return {
            "节点": payload["nodes"],
            "每节点 GPU": payload["gpu"],
            "天数": payload["days"],
            "满足样本": payload["hits"],
            "有效样本": payload["known"],
            "全部样本": payload["samples"],
            "满足率": f"{payload['rate']:.1%}"
            if payload["rate"] is not None
            else "尚无数据",
        }
    if "queues" in payload:
        data = {
            "采样": payload.get("generated_at"),
            "已过期": payload["freshness"]["stale"],
        }
        for k, q in payload["queues"].items():
            data[k] = " · ".join(
                f"{label} {v['allocated']:g}/{v['total']:g} 余 {v['remaining']:g}"
                if (v := q.get(field))
                else f"{label} 未知"
                for field, label in (("gpu", "卡"), ("cpu", "核"), ("memory", "GiB"))
                if field != "gpu" or k == "elastic"
            )
            data[k + " 任务"] = (
                f"运行 {q['running']}，排队 {q['waiting']}，超限 {q['violations']}"
                if q["complete"]
                else "采集不完整"
            )
        data["闲时可容纳（估算）"] = payload["queues"]["spot"].get("fits")
        if "capacity" in payload:
            data["共享池未分配卡"] = (payload["capacity"].get("pool") or {}).get(
                "remaining_gpu"
            )
            data["组软配额合计"] = payload["group_targets"]["sum_gpu"]
        if payload.get("warnings"):
            data["警告"] = payload["warnings"]
        return data
    if "reason" in payload:
        task = payload["task"]
        return {
            "任务": task["workload_name"],
            "状态": task["stage"],
            "采样": payload["generated_at"],
            "排队分析": payload["reason"],
            **{
                r[
                    "resource"
                ]: f"需求 {r['needed']}，剩余 {r['remaining']}，缺口 {r['shortfall']}"
                for r in payload["comparisons"]
            },
            "组内共享卡": (payload.get("group") or {}).get("over_gpu"),
        }
    if "member" in payload:
        u = payload["member"]
        g = payload.get("group") or {}
        data = {
            "账号": u["user"],
            "采样": payload["generated_at"],
            "已过期": payload["freshness"]["stale"],
            "组": u["group"],
            "个人 GPU": u["allocated_gpu"],
            "组 GPU": g.get("allocated_gpu"),
            "组软配额": g.get("gpu_quota"),
            "目标余量": g.get("remaining_gpu"),
            "共享卡": g.get("over_gpu"),
            **u["usage"],
            "个人可增闲时开发机（估算）": payload["development"][
                "additional_standard_machines"
            ],
            "排队任务": [
                t["workload_name"] for t in payload["tasks"] if t["stage"] in pt.PENDING
            ],
            "提醒": [a["message"] for a in payload["alerts"]],
        }
        for period, queues in payload["history"].items():
            for queue, r in queues.items():
                data[f"{period} {queue}"] = (
                    f"{_scalar(r['hours'])} · 覆盖 {round(r['covered_seconds'] / 3600, 2)} h"
                    if r.get("covered_seconds")
                    else "无有效采样"
                    if not r.get("unavailable")
                    else "暂不可用"
                )
        return data
    if "points" in payload and "covered_seconds" in payload:
        return {k: v for k, v in payload.items() if k != "points"}
    if "pool" in payload and payload["pool"]:
        return {
            **{k: v for k, v in payload["pool"].items() if k != "bins"},
            "采样": payload["generated_at"],
            "已过期": payload["freshness"]["stale"],
        }
    return payload


def render(payload, no_color=False):
    return _render_table(_readable(payload), no_color=no_color)
