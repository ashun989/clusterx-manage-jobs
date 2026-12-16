import {
  ChevronDown,
  ChevronRight,
  ChevronLeft,
  TriangleAlert,
} from "lucide-react";
import { useMemo, useState } from "react";
import { SharingRow } from "./SharingRow";
import type { Dashboard, Jump } from "../types";

type Alert = Dashboard["alerts"][number];
type Row = {
  key: string;
  name: string;
  owner?: string;
  target?: Record<string, string>;
  messages: Set<string>;
  labels: Set<string>;
  priority: number;
  sharing?: Alert["sharing"];
};

function category(a: Alert): [number, string] {
  if (a.code?.startsWith("resource.")) return [0, "资源超限"];
  if (a.code?.startsWith("runtime.")) return [1, "运行超时"];
  if (a.code === "utilization.low_gpu_activity") return [2, "低利用率"];
  if (a.code === "sharing.bottleneck") return [3, "资源瓶颈"];
  if (a.code === "sharing.coordinate") return [3, "分组协调"];
  return a.severity === "error" || a.severity === "critical"
    ? [1, "异常"]
    : [4, "提示"];
}

function describe(a: Alert) {
  if (a.code === "utilization.low_gpu_activity") {
    const metrics = [
      ["compute", "算力"],
      ["memory", "显存"],
      ["power", "功耗"],
    ]
      .filter(([key]) => a.message.includes(key))
      .map(([, label]) => label);
    if (metrics.length)
      return "历史" + metrics.join("、") + "指标低于或等于阈值";
  }
  return a.message;
}

function groupAlerts(d: Dashboard, stale: boolean) {
  const tasks = new Map(d.tasks.map((t) => [t.workload_id, t]));
  const rows = new Map<string, Row>();
  for (const a of d.alerts) {
    if (a.sharing && (stale || !d.pending_complete)) continue;
    const key = JSON.stringify([a.subject_type, a.subject]);
    const task =
      a.subject_type === "workload" ? tasks.get(a.subject) : undefined;
    let row = rows.get(key);
    if (!row) {
      const group = a.subject_type === "group";
      row = {
        key,
        sharing: a.sharing,
        name: task?.workload_name ?? (group ? a.subject + " 组" : a.subject),
        owner: task?.user,
        target: task
          ? { task: task.workload_id }
          : group
            ? { view: "members", group: a.subject }
            : undefined,
        labels: new Set(),
        messages: new Set(),
        priority: Infinity,
      };
      rows.set(key, row);
    }
    const [priority, label] = category(a);
    row.priority = Math.min(row.priority, priority);
    row.labels.add(label);
    row.messages.add(describe(a));
  }
  return Array.from(rows.values()).sort(
    (a, b) => a.priority - b.priority || a.name.localeCompare(b.name),
  );
}

const pageSize = 3;
export function Attention({
  d,
  jump,
  stale = false,
}: {
  d: Dashboard;
  jump: Jump;
  stale?: boolean;
}) {
  const rows = useMemo(() => groupAlerts(d, stale), [d, stale]);
  const [index, change] = useState(0);
  const [folded, fold] = useState(false);
  if (!rows.length) return null;
  const pages = Math.ceil(rows.length / pageSize);
  const page = Math.min(index, pages - 1);
  return (
    <section className="panel attention" aria-label="需要关注">
      <div className="attention-head">
        <button
          className="plain"
          onClick={() => fold(!folded)}
          aria-expanded={!folded}
          aria-controls="attention-list"
        >
          <TriangleAlert size={16} aria-hidden="true" />
          需要关注 <b>{rows.length}</b>
          <ChevronDown size={14} aria-hidden="true" />
        </button>
        {!folded && pages > 1 && (
          <div className="attention-pages">
            <button
              aria-label="上一页提醒"
              disabled={page === 0}
              onClick={() => change(page - 1)}
            >
              <ChevronLeft size={16} />
            </button>
            <span aria-live="polite">
              {page + 1} / {pages}
            </span>
            <button
              aria-label="下一页提醒"
              disabled={page === pages - 1}
              onClick={() => change(page + 1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        )}
      </div>
      <ul id="attention-list" hidden={folded}>
        {rows.slice(page * pageSize, (page + 1) * pageSize).map((row) => {
          const { target } = row;
          const message = [...row.messages].join("；");
          if (row.sharing)
            return (
              <SharingRow
                key={row.key}
                d={d}
                event={row.sharing}
                message={message}
                jump={jump}
              />
            );
          const name = [row.name, row.owner].filter(Boolean).join(" · ");
          const body = (
            <>
              <span
                className="attention-label"
                data-level={row.priority < 2 ? "error" : "warning"}
              >
                {[...row.labels].join(" · ")}
              </span>
              <span className="attention-name" title={name}>
                {row.name}
                {row.owner && <small> · {row.owner}</small>}
              </span>
              <span className="attention-reason" title={message}>
                {message}
              </span>
              {target && <ChevronRight size={16} aria-hidden="true" />}
            </>
          );
          return (
            <li key={row.key}>
              {target ? (
                <button
                  className="attention-row plain"
                  onClick={() => jump(target)}
                >
                  {body}
                </button>
              ) : (
                <div className="attention-row">{body}</div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
