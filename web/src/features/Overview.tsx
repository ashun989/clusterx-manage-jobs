import { useState, lazy, Suspense, useMemo, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Cpu,
  Layers3,
  Hourglass,
  Activity,
  ChevronRight,
  TriangleAlert,
} from "lucide-react";
import { api } from "../api";
import { type Dashboard, type Point, type Jump, pct, when } from "../types";
const Chart = lazy(() => import("./Chart"));
type Props = { d: Dashboard; jump: Jump };
export function Metrics({ d, jump }: Props) {
  const c = d.capacity,
    m = d.telemetry;
  const count = d.tasks.filter(
    (t) => t.stage === "WAITING" || t.stage === "PARTIAL",
  ).length;
  return (
    <div className="metrics">
      <button onClick={() => jump({ view: "tasks" })}>
        <span>
          <Cpu />
          已分配 GPU
        </span>
        <strong>
          {c.allocated_gpu}
          <small> / {c.total_gpu} 卡</small>
        </strong>
        <small>
          占队列配额 {pct((c.allocated_gpu / Math.max(1, c.total_gpu)) * 100)}
        </small>
        <i
          style={{
            width:
              Math.min(
                100,
                (c.allocated_gpu / Math.max(1, c.total_gpu)) * 100,
              ) + "%",
          }}
        />
      </button>
      <button onClick={() => jump({ view: "members" })}>
        <span>
          <Layers3 />
          剩余配额
        </span>
        <strong>
          {c.remaining_gpu}
          <small> 卡</small>
        </strong>
        <small>实际可调度量以平台为准</small>
      </button>
      <button onClick={() => jump({ view: "tasks", stage: "queue" })}>
        <span>
          <Hourglass />
          等待分配
        </span>
        <strong>
          {d.pending_complete ? c.waiting_gpu : "—"}
          <small> 卡</small>
        </strong>
        <small>
          {d.pending_complete ? count + " 个任务等待资源" : "资源明细待核实"}
        </small>
      </button>
      <button onClick={() => jump({ view: "history" })}>
        <span>
          <Activity />
          平均算力利用率
        </span>
        <strong>{pct(m.gpu_compute_util_avg_pct)}</strong>
        <small>
          算力覆盖 {m.compute_reported_gpu_count} / {c.attributed_gpu} 卡
        </small>
      </button>
    </div>
  );
}
export function Overview({ d, jump, dark }: Props & { dark: boolean }) {
  const [h, set] = useState(6);
  const cache = useQueryClient();
  type Trend = {
    points: { generated_at: string; allocated_gpu: number | null }[];
  };
  useEffect(() => {
    cache.setQueryData<Trend>(["trend", h], (old) => {
      if (!old || old.points.at(-1)?.generated_at === d.generated_at)
        return old;
      const min = Date.parse(d.generated_at) - h * 3600000;
      return {
        points: [
          ...old.points.filter((p) => Date.parse(p.generated_at) >= min),
          {
            generated_at: d.generated_at,
            allocated_gpu: d.capacity.allocated_gpu,
          },
        ],
      };
    });
  }, [d, h, cache]);
  const { data, error } = useQuery({
    queryKey: ["trend", h],
    staleTime: Math.min(300000, d.interval_s * 5000),
    refetchInterval: Math.min(300000, d.interval_s * 5000),
    queryFn: ({ signal }) =>
      api<{ points: { generated_at: string; allocated_gpu: number | null }[] }>(
        "/history?limit=500&since=" +
          encodeURIComponent(new Date(Date.now() - h * 3600000).toISOString()),
        { signal },
      ),
  });
  const points = useMemo(() => {
    const series: Point[] = (data?.points ?? []).map((p) => ({
      ts: Date.parse(p.generated_at) / 1000,
      gpu: p.allocated_gpu,
      util: null,
      power: null,
      waiting: null,
    }));
    const ts = Date.parse(d.generated_at) / 1000;
    const last = series.at(-1);
    if (!last || last.ts < ts)
      series.push({
        ts,
        gpu: d.capacity.allocated_gpu,
        util: null,
        power: null,
        waiting: null,
      });
    const result: Point[] = [];
    for (const point of series) {
      const last = result.at(-1);
      if (
        last &&
        point.ts - last.ts > Math.max(2 * d.interval_s, (3 * h * 3600) / 500)
      )
        result.push({
          ts: last.ts + d.interval_s,
          gpu: null,
          waiting: null,
          util: null,
          power: null,
        });
      result.push(point);
    }
    return result;
  }, [data, d]);
  const groups = [...d.groups].sort(
    (a, b) => b.allocated_gpu - a.allocated_gpu,
  );
  return (
    <>
      <div className="overview">
        <section className="panel trend">
          <div className="tools">
            <h2>GPU 分配趋势</h2>
            <div className="seg">
              {[1, 6, 24].map((n) => (
                <button key={n} aria-pressed={h === n} onClick={() => set(n)}>
                  {n}h
                </button>
              ))}
            </div>
          </div>
          <div className="caption">
            <i /> 已分配 GPU · 卡
            {!error && points.length > 1 && (
              <span>{when(points[0].ts * 1000)} 起</span>
            )}
            <button
              className="plain"
              onClick={() => jump({ view: "history", range: h + "h" })}
            >
              历史分析 <ChevronRight size={14} />
            </button>
          </div>
          {error ? (
            <p className="empty">历史趋势暂不可用</p>
          ) : points.length < 2 ? (
            <p className="empty">等待下一次采样…</p>
          ) : (
            <Suspense fallback={<p className="empty">加载趋势…</p>}>
              <Chart points={points} metric="gpu" dark={dark} />
            </Suspense>
          )}
        </section>
        <section className="panel groups">
          <div className="tools">
            <h2>分组用量</h2>
            <small>已分配 / 软配额 · 卡</small>
          </div>
          {groups.map((g) => (
            <button
              key={g.group}
              onClick={() => jump({ view: "members", group: g.group })}
              title={
                g.members.length +
                " 人 · " +
                (g.extra_gpu ? "共享 " + g.extra_gpu + " 卡" : "查看全部成员")
              }
            >
              <span title={g.group}>{g.group}</span>
              <div className="bar">
                <i
                  style={{
                    width:
                      Math.min(
                        100,
                        (100 * g.allocated_gpu) /
                          Math.max(1, g.gpu_quota ?? d.capacity.total_gpu),
                      ) + "%",
                    background: g.extra_gpu ? "var(--gold)" : undefined,
                  }}
                />
              </div>
              <b>
                {g.allocated_gpu} <small>/ {g.gpu_quota ?? "不限"}</small>
              </b>
            </button>
          ))}
        </section>
      </div>
      {d.alerts.length > 0 && (
        <details className="notice" open={d.alerts.length <= 2}>
          <summary>
            <TriangleAlert size={14} /> 需要关注 · {d.alerts.length} 项
            {d.tasks.some((t) => t.resource_violation) && " · 含资源超限"}
          </summary>
          {d.alerts.map((a, i) => {
            const t = d.tasks.find((t) => t.workload_id === a.subject);
            return (
              <button
                key={i}
                className="plain"
                onClick={() =>
                  jump(
                    t
                      ? { task: t.workload_id }
                      : a.subject_type === "group"
                        ? { view: "members", group: a.subject }
                        : { view: "tasks", stage: "issues" },
                  )
                }
              >
                {t?.workload_name ?? a.subject}　{a.message}
              </button>
            );
          })}
        </details>
      )}
    </>
  );
}
