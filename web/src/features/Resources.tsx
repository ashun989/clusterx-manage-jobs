import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import type { components } from "../generated";
import { duration, fmt, pct, type Jump } from "../types";
import { api, errorMessage } from "../api";
const Chart = lazy(() => import("./Chart"));
type Data = components["schemas"]["ResourceReport"];
const labels = {
  gpu: ["已分配 GPU", "卡", "卡时"],
  cpu: ["CPU", "核", "核时"],
  memory: ["内存", "GiB", "GiB·时"],
  machines: ["开发机", "台", "台时"],
  violations: ["超限任务", "项", "任务小时"],
  queued: ["排队任务", "项", "任务小时"],
  util: ["平均算力", "%", ""],
};
type Key = keyof typeof labels;
const date = (t: number | null) =>
  t == null
    ? "暂无"
    : new Date(t * 1000).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      });
function exportData(r: Data) {
  const rows = [
    [
      "时间（北京时间）",
      ...Object.values(labels).map(
        ([label, unit]) => label + " (" + unit + ")",
      ),
    ],
    ...r.points.map((p) => [
      date(p.ts),
      ...Object.keys(labels).map((k) => String(p[k as Key] ?? "")),
    ]),
    [],
    ["资源", "累计", "平均", "峰值"],
    ...Object.entries(labels).map(([k, [label, , unit]]) => [
      label,
      r.hours[k] != null ? r.hours[k] + " " + unit : "",
      String(r.average[k] ?? ""),
      String(r.peak[k] ?? ""),
    ]),
    ["有效覆盖秒数", String(r.covered_seconds)],
    ["统计起点", date(r.first)],
  ];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob(
      [
        "\ufeff" +
          rows
            .map((row) =>
              row.map((x) => '"' + x.replaceAll('"', '""') + '"').join(","),
            )
            .join("\r\n"),
      ],
      { type: "text/csv;charset=utf-8" },
    ),
  );
  a.download = "pt-resources.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
type Params = {
  start: number;
  end: number;
  scope: string;
  name: string;
  dark: boolean;
  f: Record<string, string>;
  jump: Jump;
};
export function Resources({ start, end, scope, name, dark, f, jump }: Params) {
  const fleet = f.fleet === "spot" ? "spot" : "elastic";
  const spot = fleet === "spot";
  const kind = spot ? "aid" : f.kind || "all";
  const [metric, set] = useState<Key>(spot ? "cpu" : "gpu");
  const keys = (Object.keys(labels) as Key[]).filter(
    (k) =>
      !(spot && ["gpu", "util"].includes(k)) &&
      !(kind !== "aid" && kind !== "all" && k === "machines"),
  );
  const shown = keys.includes(metric) ? metric : keys[0];
  const params = new URLSearchParams({
    start: String(start),
    end: String(end),
    scope,
    name,
    fleet,
    kind,
  });
  const { data: r, error } = useQuery({
    queryKey: ["resources", params.toString()],
    queryFn: ({ signal }) => api<Data>("/resource-usage?" + params, { signal }),
    retry: 1,
    staleTime: 60000,
  });
  const [label, unit] = labels[shown];
  return (
    <section className="panel analysis resource-history">
      <div className="tools">
        <div className="seg">
          {[
            ["elastic", "P 弹性队列"],
            ["spot", "CPU 闲时队列"],
          ].map(([k, label]) => (
            <button
              key={k}
              aria-pressed={fleet === k}
              onClick={() => {
                set(k === "spot" ? "cpu" : "gpu");
                jump({ ...f, fleet: k, kind: "" });
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <select
          aria-label="历史任务类型"
          disabled={spot}
          value={kind}
          onChange={(e) => jump({ ...f, kind: e.target.value })}
        >
          <option value="all">全部类型</option>
          <option value="trainingJob">训练任务</option>
          <option value="air">推理部署</option>
          <option value="aid">开发机</option>
        </select>
        <button disabled={!r?.first} onClick={() => r && exportData(r)}>
          <Download size={14} />
          导出 CSV
        </button>
      </div>
      {error ? (
        <p role="alert">{errorMessage(error)}</p>
      ) : !r ? (
        <p className="empty">正在汇总采样…</p>
      ) : (
        <>
          <p className="coverage-line">
            统计起点 {date(r.first)}（北京时间） · 有效覆盖{" "}
            {duration(r.covered_seconds)} ·{" "}
            {pct((r.covered_seconds * 100) / (end - start))}
            {!!r.partial_samples &&
              " · 跳过 " + r.partial_samples + " 条不完整采样"}
          </p>
          {r.first == null ? (
            <p className="empty">
              所选时段没有有效采样。资源统计始于 {date(r.since)}。
            </p>
          ) : (
            <>
              <div className="resource-tabs">
                {keys.map((k) => (
                  <button
                    key={k}
                    aria-pressed={shown === k}
                    onClick={() => set(k)}
                  >
                    <span>{labels[k][0]}</span>
                    <b>
                      {k === "util"
                        ? pct(r.average[k])
                        : r.hours[k] == null
                          ? "—"
                          : r.hours[k].toLocaleString("zh-CN", {
                              maximumFractionDigits: 2,
                            })}
                    </b>
                    <small>{labels[k][2] || "按上报时长加权"}</small>
                  </button>
                ))}
              </div>
              <div className="tools">
                <h2>
                  {name || "全队列"} · {label}
                </h2>
                <span>平均 {fmt(r.average[shown], " " + unit)}</span>
                {shown !== "util" && (
                  <span>峰值 {fmt(r.peak[shown], " " + unit)}</span>
                )}
              </div>
              <Suspense fallback={<p>加载图表…</p>}>
                <Chart points={r.points} metric={shown} dark={dark} />
              </Suspense>
              <div className="tools">
                <span>采样时已等待 · 平均 {duration(r.mean_wait)}</span>
                <span>最长 {duration(r.max_wait)}</span>
              </div>
              <p className="note">
                按任务已占用的资源规格和采样间隔估算，未分配的请求不计入用量。推理部署按副本规格估算，缺失超过两轮的时间不计入。排队时长按采样时仍在等待的任务统计。
              </p>
            </>
          )}
        </>
      )}
    </section>
  );
}
