import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import type { Dashboard, Jump } from "../types";
type Point = {
  ts: number;
  whole: number | null;
  fragments: number | null;
  standard: number | null;
  free: number | null;
  waiting: number | null;
  fits: number | null;
};
type History = {
  first: number | null;
  last: number | null;
  samples: number;
  known: number;
  hits: number;
  rate: number | null;
  cells: { day: number; hour: number; known: number; hits: number }[];
  points: Point[];
};
const percent = (v: number | null) =>
  v == null ? "—" : (100 * v).toFixed(1) + "%";
const date = (v: number | null) =>
  v == null
    ? "—"
    : new Date(v * 1000).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
const metrics = {
  fits: "综合可用节点",
  whole: "全卡空闲节点",
  fragments: "碎片 GPU",
  standard: "标准训练余量",
  free: "共享池空闲 GPU",
  waiting: "排队 GPU",
};
export function CapacityHistory({
  d,
  jump,
  f,
}: {
  d: Dashboard;
  jump: Jump;
  f: Record<string, string>;
}) {
  const [days, period] = useState(7);
  const [metric, pick] = useState<keyof typeof metrics>("fits");
  const [gpu, g] = useState(
    d.training_tiers.find((t) => t.gpu === Number(f.gpu))?.gpu ??
      d.training_tiers.at(-1)?.gpu ??
      8,
  );
  const [nodes, n] = useState(f.nodes ?? "1");
  const valid = Number.isInteger(+nodes) && +nodes > 0 && +nodes <= 5000;
  const q = useQuery({
    queryKey: ["supply-history", gpu, nodes, days, d.snapshot_id],
    enabled: valid,
    queryFn: ({ signal }) =>
      api<History>(
        "/planning/history?gpu=" +
          gpu +
          "&nodes=" +
          Number(nodes) +
          "&days=" +
          days,
        { signal },
      ),
    gcTime: 60000,
  });
  const data = q.data;
  const points = data?.points ?? [],
    max = Math.max(1, ...points.map((p) => p[metric] ?? 0));
  const lookup = new Map(data?.cells.map((c) => [c.day * 24 + c.hour, c]));
  const byTime = new Map(points.map((p) => [p.ts, p]));
  return (
    <>
      <div className="tools">
        <div className="seg">
          <button onClick={() => jump({ view: "history" })}>资源用量</button>
          <button onClick={() => jump({ view: "history", mode: "ranking" })}>
            GPU 排名与功耗
          </button>
          <button aria-pressed>训练容量</button>
        </div>
      </div>
      <section className="panel pad6">
        <div className="line6">
          <h2>历史资源满足率</h2>
          <div className="tools">
            <label>
              节点数{" "}
              <input
                type="number"
                min="1"
                max="5000"
                value={nodes}
                onChange={(e) => n(e.target.value)}
              />
            </label>
            <select
              aria-label="每节点卡数"
              value={gpu}
              onChange={(e) => g(+e.target.value)}
            >
              {d.training_tiers.map((t) => (
                <option key={t.gpu} value={t.gpu}>
                  每节点 {t.gpu} 卡
                </option>
              ))}
            </select>
            <select
              aria-label="统计天数"
              value={days}
              onChange={(e) => period(+e.target.value)}
            >
              {[1, 7, 14, 30].map((v) => (
                <option key={v} value={v}>
                  近 {v} 天
                </option>
              ))}
            </select>
          </div>
        </div>
        {!valid ? (
          <p>请输入有效的节点数。</p>
        ) : !data ? (
          <p>{q.isError ? "暂时无法读取容量历史。" : "正在读取…"}</p>
        ) : !data.samples ? (
          <p>该时段尚无容量记录，从首次有效采样开始统计。</p>
        ) : (
          <>
            <div className="request6">
              <b>{percent(data.rate)}</b>
              <span>
                {data.hits} / {data.known} 次有效采样满足 · 未知{" "}
                {data.samples - data.known} 次
              </span>
            </div>
            <small>
              实际采样 {date(data.first)} – {date(data.last)}
              （北京时间）。空白表示缺少有效采样，满足率不代表任务启动概率。
            </small>
            <div className="scroll6">
              <div className="heat6">
                <span />
                {Array.from({ length: 24 }, (_, i) => (
                  <span key={i}>{i}</span>
                ))}
                {Array.from({ length: 7 }, (_, i) => (
                  <div className="week6" key={i}>
                    <span>周{"一二三四五六日"[i]}</span>
                    {Array.from({ length: 24 }, (_, j) => {
                      const c = lookup.get(i * 24 + j);
                      const v = c?.known ? c.hits / c.known : null;
                      const title =
                        "周" +
                        "一二三四五六日"[i] +
                        " " +
                        j +
                        " 时 · " +
                        percent(v) +
                        " · " +
                        (c?.known ?? 0) +
                        " 次有效采样";
                      return (
                        <i
                          key={j}
                          title={title}
                          aria-label={title}
                          style={{
                            background:
                              v == null
                                ? "var(--line-subtle)"
                                : "color-mix(in srgb,var(--mint) " +
                                  (14 + 86 * v) +
                                  "%,var(--surface))",
                          }}
                        />
                      );
                    })}
                  </div>
                ))}
              </div>
            </div>
            <small>
              浅绿 0%　▁ ▂ ▃ ▅ ▇　深绿 100%　·　悬停查看各小时样本数
            </small>
            <div className="line6">
              <h2>容量变化 · 小时均值</h2>
              <select
                aria-label="容量指标"
                value={metric}
                onChange={(e) => pick(e.target.value as keyof typeof metrics)}
              >
                {Object.entries(metrics).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div className="trend6">
              {Array.from(
                { length: 1 + (points.at(-1)!.ts - points[0].ts) / 3600 },
                (_, i) => {
                  const ts = points[0].ts + i * 3600;
                  const v = byTime.get(ts)?.[metric];
                  return (
                    <i
                      key={ts}
                      title={date(ts) + " · " + (v ?? "无数据")}
                      style={{
                        height:
                          v == null ? 0 : Math.max(1, (100 * v) / max) + "%",
                      }}
                    />
                  );
                },
              )}
            </div>
            <div className="line6">
              <small>{date(data.first)}</small>
              <small>
                峰值{" "}
                {points.some((p) => p[metric] != null)
                  ? Math.max(...points.map((p) => p[metric] ?? 0))
                  : "—"}
              </small>
              <small>{date(data.last)}</small>
            </div>
            <button
              onClick={() => jump({ view: "plan", gpu: String(gpu), nodes })}
            >
              按此规格规划
            </button>
          </>
        )}
      </section>
    </>
  );
}
