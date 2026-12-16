import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, CalendarClock, ChevronDown } from "lucide-react";
import { Resources } from "./Resources";
import { api, errorMessage } from "../api";
import {
  type Report,
  type Dashboard,
  type Summary,
  type Jump,
  fmt,
  pct,
  duration,
} from "../types";
import type { Metric } from "./Chart";
const Chart = lazy(() => import("./Chart"));
const metrics = {
  gpu: "分配量",
  util: "算力",
  power: "功耗",
  waiting: "等待量",
};
const shanghai = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const stamp = (ts?: number | null) =>
  ts == null ? "暂无数据" : shanghai.format(ts * 1000);

const brief = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export function HistoryCoverage({
  r,
  start,
  end,
}: {
  r: Report;
  start: number;
  end: number;
}) {
  const seconds = Math.min(end - start, Math.max(0, r.covered_seconds));
  const ratio = (seconds / (end - start)) * 100;
  const percent =
    ratio > 0 && ratio < 0.1
      ? "<0.1%"
      : ratio < 100 && ratio > 99.9
        ? ">99.9%"
        : Number(ratio.toFixed(1)) + "%";
  return (
    <details className="coverage">
      <summary>
        <CalendarClock size={16} aria-hidden="true" />
        <span>
          {r.first == null ? (
            "所选区间暂无记录"
          ) : (
            <>
              统计起点 <b>{brief.format(r.first * 1000)}</b>
            </>
          )}{" "}
          <small>北京时间</small>
        </span>
        <span className="coverage-meter">
          <span className="bar" aria-hidden="true">
            <i style={{ width: ratio + "%" }} />
          </span>
          有效覆盖 <b>{duration(seconds)}</b> · {percent}
        </span>
        <span className="coverage-toggle">
          时间详情 <ChevronDown size={14} aria-hidden="true" />
        </span>
      </summary>
      <div>
        <dl>
          <div>
            <dt>所选区间</dt>
            <dd>
              {stamp(start)} 至 {stamp(end)}
            </dd>
          </div>
          <div>
            <dt>实际统计起点</dt>
            <dd>{stamp(r.first)}</dd>
          </div>
          <div>
            <dt>队列最早记录</dt>
            <dd>{stamp(r.queue_since)}</dd>
          </div>
          <div>
            <dt>分组与成员最早记录</dt>
            <dd>{stamp(r.breakdown_since)}</dd>
          </div>
        </dl>
        <small>
          有效覆盖按所选时段内有数据的时长计算。
          {r.first != null && r.first > start && "较早的时段未计入用量。"}
          卡时按相邻采样间隔估算，断采最多延续两轮。平均算力按上报卡数和时长加权。分组与成员仅统计归属完整的采样。
          {r.partial_samples > 0 &&
            "已排除 " + r.partial_samples + " 个不完整样本。"}
        </small>
      </div>
    </details>
  );
}

function csvCell(value: unknown) {
  const s = String(value ?? "");
  return (
    '"' + (/^[\s]*[=+@-]/.test(s) ? "'" : "") + s.replaceAll('"', '""') + '"'
  );
}
export function csv(r: Report) {
  const lines = [
    ["范围", "名称", "GPU 卡时", "平均算力 %", "峰值卡数", "最长排队秒数"],
  ];
  for (const [label, rows] of [
    ["所选对象", [r.totals]],
    ["组", r.groups],
    ["成员", r.users],
  ] as const)
    for (const u of rows)
      lines.push([
        label,
        u.name || "队列",
        String(u.hours),
        String(u.utilization ?? ""),
        String(u.peak),
        String(u.max_wait ?? ""),
      ]);
  lines.push([], ["采样时间", "分配 GPU", "等待 GPU", "算力 %", "功耗 W"]);
  for (const p of r.points)
    lines.push([
      new Date(p.ts * 1000).toISOString(),
      ...[p.gpu, p.waiting, p.util, p.power].map((n) => String(n ?? "")),
    ]);
  lines.push(
    [],
    ["统计时间", "北京时间"],
    ["队列统计起点", stamp(r.queue_since)],
    ["分组与成员统计起点", stamp(r.breakdown_since)],
    ["所选对象在区间内的统计起点", stamp(r.first)],
    ["有效覆盖秒数", String(Math.round(r.covered_seconds))],
  );
  return "\ufeff" + lines.map((row) => row.map(csvCell).join(",")).join("\r\n");
}
function download(r: Report) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([csv(r)], { type: "text/csv;charset=utf-8" }),
  );
  link.download = "pt-usage-" + new Date().toISOString().slice(0, 10) + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function Ranking({
  rows,
  scope,
  choose,
}: {
  rows: Summary[];
  scope: string;
  choose: (key: string) => void;
}) {
  return (
    <section className="panel">
      <div className="tools">
        <h2>{scope === "group" ? "分组" : "成员"}统计</h2>
        <small>点击名称查看趋势</small>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>GPU 卡时</th>
              <th>算力</th>
              <th>峰值</th>
              <th>最长排队</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name}>
                <td>
                  <button
                    className="plain"
                    onClick={() => choose(scope + ":" + r.name)}
                  >
                    {r.name}
                  </button>
                </td>
                <td>{r.hours}</td>
                <td>{pct(r.utilization)}</td>
                <td>{r.peak}</td>
                <td>{duration(r.max_wait)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length && <p className="empty">所选时段还没有分项采样</p>}
    </section>
  );
}
export function History({
  d,
  f,
  jump,
  dark,
}: {
  d: Dashboard;
  f: Record<string, string>;
  jump: Jump;
  dark: boolean;
}) {
  const rank = f.mode === "ranking";
  const [metric, setMetric] = useState<Metric>("gpu");
  const range = f.range ?? "24h",
    custom = range === "custom";
  const ranges: Record<string, number> = {
    "1h": 1,
    "6h": 6,
    "24h": 24,
    "7d": 168,
    "30d": 720,
  };
  const end = custom
    ? Date.parse(f.end) / 1000
    : Math.floor(Date.parse(d.generated_at) / 1000) + 1;
  const start = custom
    ? Date.parse(f.start) / 1000
    : end - (ranges[range] ?? 24) * 3600;
  const valid =
    start > 0 &&
    end > start &&
    end - start <= 31 * 86400 &&
    end <= Date.now() / 1000 + 300;
  const scope = f.group ? "group" : f.user ? "user" : "queue",
    name = f[scope] ?? "";
  const select = (key: string) => {
    const [s, ...n] = key.split(":");
    jump({ ...f, group: "", user: "", [s]: n.join(":") });
  };
  const query = useQuery({
    queryKey: ["analytics", start, end, scope, name],
    enabled: valid && rank,
    staleTime: 60000,
    retry: 1,
    queryFn: ({ signal }) =>
      api<Report>(
        "/analytics?" +
          new URLSearchParams({
            start: String(start),
            end: String(end),
            scope,
            name,
          }),
        { signal },
      ),
  });
  const r = query.data;
  const users = new Set([
    ...d.users.map((u) => u.user),
    ...(r?.users.map((u) => u.name) ?? []),
    ...(f.user ? [f.user] : []),
  ]);
  const groups = new Set([
    ...d.groups.map((g) => g.group),
    ...(r?.groups.map((g) => g.name) ?? []),
    ...(f.group ? [f.group] : []),
  ]);
  return (
    <>
      <div className="tools">
        <div className="seg">
          <button aria-pressed={!rank} onClick={() => jump({ ...f, mode: "" })}>
            资源用量
          </button>
          <button
            aria-pressed={rank}
            onClick={() => jump({ ...f, mode: "ranking" })}
          >
            GPU 排名与功耗
          </button>
          <button onClick={() => jump({ view: "history", mode: "capacity" })}>
            训练容量
          </button>
        </div>
        <select
          aria-label="统计对象"
          value={scope + ":" + name}
          onChange={(e) => select(e.target.value)}
        >
          <option value="queue:">全队列</option>
          <optgroup label="分组">
            {Array.from(groups, (g) => (
              <option key={g} value={"group:" + g}>
                {g}
              </option>
            ))}
          </optgroup>
          <optgroup label="成员">
            {Array.from(users, (u) => (
              <option key={u} value={"user:" + u}>
                {u}
              </option>
            ))}
          </optgroup>
        </select>
        <div className="seg">
          {[...Object.keys(ranges), "custom"].map((k) => (
            <button
              key={k}
              aria-pressed={range === k}
              onClick={() => jump({ ...f, range: k })}
            >
              {k === "custom" ? "自定义" : k}
            </button>
          ))}
        </div>
        {rank && (
          <button disabled={!r} onClick={() => r && download(r)}>
            <Download size={14} />
            导出 CSV
          </button>
        )}
      </div>
      {custom && (
        <div className="tools">
          {["start", "end"].map((k) => (
            <input
              key={k}
              aria-label={k === "start" ? "开始时间" : "结束时间"}
              type="datetime-local"
              value={f[k] ?? ""}
              onChange={(e) => jump({ ...f, [k]: e.target.value }, true)}
            />
          ))}
        </div>
      )}
      {!valid ? (
        <p className="empty">请选择不超过 31 天的有效时段</p>
      ) : !rank ? (
        <Resources {...{ start, end, scope, name, dark, f, jump }} />
      ) : query.error ? (
        <p role="alert">{errorMessage(query.error)}</p>
      ) : !r ? (
        <p className="empty">正在统计采样记录…</p>
      ) : (
        <>
          <section className="panel analysis">
            <HistoryCoverage r={r} start={start} end={end} />
            <div className="tools">
              <h2>{name || "队列"}趋势</h2>
              <div className="seg">
                {(Object.keys(metrics) as Metric[]).map((k) => (
                  <button
                    key={k}
                    aria-pressed={metric === k}
                    onClick={() => setMetric(k)}
                  >
                    {metrics[k]}
                  </button>
                ))}
              </div>
            </div>
            {r.first == null ? (
              <p className="empty">该时段暂无可用数据</p>
            ) : (
              <>
                <div className="tools">
                  <b>{r.totals.hours} GPU 卡时</b>
                  <span>平均算力 {pct(r.totals.utilization)}</span>
                  <span>峰值 {r.totals.peak} 卡</span>
                </div>
                <Suspense fallback={<p>加载图表…</p>}>
                  <Chart points={r.points} dark={dark} metric={metric} />
                </Suspense>
                <div className="tools">
                  <small>各次采样的最长排队时长</small>
                  {["<10 分", "10–30 分", "30–60 分", "≥60 分"].map((n, i) => (
                    <span key={n}>
                      {n}　<b>{r.wait_distribution[i]} 次</b>
                    </span>
                  ))}
                </div>
              </>
            )}
          </section>
          <div className="pair">
            <Ranking rows={r.groups} scope="group" choose={select} />
            <Ranking rows={r.users} scope="user" choose={select} />
          </div>
        </>
      )}
    </>
  );
}
