import { useState, lazy, Suspense, useMemo, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, Layers3, Hourglass, Activity, ChevronRight } from "lucide-react";
import { TrainingTiers } from "./TrainingTiers";
import { PoolMetric, PoolInfo } from "./Pool";
import { Attention } from "./Attention";
import { api } from "../api";
import {
  type Dashboard,
  type Point,
  type Jump,
  fmt,
  pct,
  when,
} from "../types";
const Chart = lazy(() => import("./Chart"));
type Props = { d: Dashboard; jump: Jump };
function ResourceLine({
  label,
  unit,
  value,
}: {
  label: string;
  unit: string;
  value: Dashboard["queues"]["elastic"]["cpu"];
}) {
  const percent = value?.total ? (100 * value.allocated) / value.total : null;
  return (
    <div className="resource-row">
      <div className="between">
        <b>{label}</b>
        <span>
          {value ? (
            <>
              <strong>{fmt(value.allocated)}</strong> / {fmt(value.total)}{" "}
              {unit}
            </>
          ) : (
            "配额暂不可用"
          )}
        </span>
      </div>
      <div className="bar" aria-hidden="true">
        <i style={{ width: Math.min(percent ?? 0, 100) + "%" }} />
      </div>
      <small className="between">
        <span>{pct(percent)}</span>
        <span>剩余 {fmt(value?.remaining, " " + unit)}</span>
      </small>
    </div>
  );
}

export function Metrics({ d, jump }: Props) {
  const [open, show] = useState(false);
  const [tierOpen, setTierOpen] = useState(false);
  const { elastic: p, spot: s } = d.queues;
  return (
    <>
      <div className="queue-deck">
        <section className="panel queue-card primary">
          <header>
            <span>
              <Layers3 size={18} />
            </span>
            <h2>P 弹性队列</h2>
            {!!d.training_tiers?.length && (
              <button
                className="tier-toggle"
                aria-expanded={tierOpen}
                aria-controls={tierOpen ? "training-tiers" : undefined}
                onClick={() => setTierOpen((value) => !value)}
              >
                训练规格 <ChevronRight size={14} />
              </button>
            )}
            <button
              className="plain"
              onClick={() => jump({ view: "tasks", fleet: "elastic" })}
            >
              查看任务 <ChevronRight size={15} />
            </button>
          </header>
          <div className="resource-grid">
            <ResourceLine label="GPU" value={p.gpu} unit="卡" />
            <ResourceLine label="CPU" value={p.cpu} unit="核" />
            <ResourceLine label="内存" value={p.memory} unit="GiB" />
          </div>
          {tierOpen && !!d.training_tiers?.length && (
            <TrainingTiers tiers={d.training_tiers} />
          )}
          <div className="queue-foot">
            <PoolMetric
              c={d.capacity}
              open={open}
              toggle={() => show((v) => !v)}
            />
            <button onClick={() => jump({ view: "tasks", stage: "gpu_queue" })}>
              <span>
                <Hourglass size={14} />
                排队
              </span>
              <strong>{p.complete ? fmt(p.waiting, " 项") : "待核实"}</strong>
              <small>
                等待 {p.complete ? fmt(d.capacity.waiting_gpu, " 卡") : "—"}
              </small>
            </button>
            <button onClick={() => jump({ view: "history" })}>
              <span>
                <Activity size={14} />
                平均算力
              </span>
              <strong>{pct(d.telemetry.gpu_compute_util_avg_pct)}</strong>
              <small>
                覆盖 {d.telemetry.compute_reported_gpu_count} /{" "}
                {d.capacity.attributed_gpu} 卡
              </small>
            </button>
          </div>
        </section>
        <section className="panel queue-card secondary">
          <header>
            <span>
              <Cpu size={18} />
            </span>
            <h2>CPU 闲时队列</h2>
            <button
              className="plain"
              onClick={() => jump({ view: "tasks", kind: "spot" })}
            >
              查看开发机 <ChevronRight size={15} />
            </button>
          </header>
          <div className="resource-grid">
            <ResourceLine label="CPU" value={s.cpu} unit="核" />
            <ResourceLine label="内存" value={s.memory} unit="GiB" />
          </div>
          <div className="queue-foot">
            <button onClick={() => jump({ view: "tasks", kind: "spot" })}>
              <span>开发机</span>
              <strong>{s.complete ? fmt(s.running, " 台") : "待核实"}</strong>
              <small>
                {s.complete ? fmt(s.waiting, " 台排队") : "采集不完整"}
              </small>
            </button>
            <button
              onClick={() =>
                jump({ view: "tasks", kind: "spot", stage: "limits" })
              }
            >
              <span>资源超限</span>
              <strong className={s.violations ? "warn-value" : ""}>
                {s.complete ? fmt(s.violations, " 台") : "—"}
              </strong>
              <small>查看异常</small>
            </button>
            <button
              onClick={() => jump({ view: "history", fleet: "spot" })}
              title="按当前剩余配额和单机上限估算，不保证可立即启动"
            >
              <span>配额可容纳</span>
              <strong>
                {s.fits == null ? "未知" : "约 " + fmt(s.fits, " 台")}
              </strong>
              <small>
                按 {fmt(s.standard_cpu)} 核 / {fmt(s.standard_memory)} GiB
              </small>
            </button>
          </div>
        </section>
      </div>
      <PoolInfo c={d.capacity} open={open} />
    </>
  );
}
export function Overview({
  d,
  jump,
  dark,
  stale,
}: Props & { dark: boolean; stale: boolean }) {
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
      <Attention d={d} jump={jump} stale={stale} />
    </>
  );
}
