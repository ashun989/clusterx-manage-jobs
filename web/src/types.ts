import type { components } from "./generated";
type S = components["schemas"];
export type Task = S["Task"];
export type Workload = Task;
export type Dashboard = S["Dashboard"];
export type Detail = S["Detail"];
export type Report = S["Report"];
export type Point = S["Point"];
export type Summary = S["Summary"];
export type Jump = (filters: Record<string, string>, replace?: boolean) => void;
export const stages = {
  RUNNING: "运行中",
  STARTING: "启动中",
  WAITING: "排队中",
  PARTIAL: "部分分配",
  TERMINATING: "释放中",
};
export const fmt = (n?: number | null, unit = "") =>
  n == null
    ? "—"
    : n.toLocaleString("zh-CN", { maximumFractionDigits: 1 }) + unit;
export const pct = (n?: number | null) => fmt(n, "%");
export function duration(s?: number | null) {
  if (s == null) return "—";
  return s < 60
    ? Math.floor(s) + " 秒"
    : s < 3600
      ? Math.floor(s / 60) + " 分"
      : Math.floor(s / 3600) + " 小时 " + Math.floor((s % 3600) / 60) + " 分";
}
export const when = (ts: string | number) =>
  new Date(ts).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
export function warning(msg: string) {
  return msg
    .replace(
      /ignored (\d+) ambiguous Pod telemetry mappings/,
      "$1 个实例的设备映射有歧义，已排除",
    )
    .replace(
      /per-GPU telemetry covered (\d+)\/(\d+) attributed GPUs/,
      "已采集 $1 / $2 张卡的设备指标，缺失部分不计入平均值",
    );
}
export const demo =
  import.meta.env.DEV && new URLSearchParams(location.search).has("demo");
