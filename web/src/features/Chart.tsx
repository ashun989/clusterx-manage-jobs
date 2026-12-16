import { useEffect, useRef } from "react";
import { init, use } from "echarts/core";
import { LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);
export type Metric = "gpu" | "util" | "power" | "waiting";
type Quantity =
  | Metric
  | "cpu"
  | "memory"
  | "machines"
  | "violations"
  | "queued";
export const metricNames = {
  gpu: "已分配 GPU",
  cpu: "CPU",
  memory: "内存",
  machines: "开发机",
  violations: "超限任务",
  queued: "排队任务",
  util: "算力利用率",
  power: "总功耗",
  waiting: "待分配 GPU",
};
export default function Chart({
  points,
  metric,
  dark,
}: {
  points: ({ ts: number } & Partial<Record<Quantity, number | null>>)[];
  metric: Quantity;
  dark: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<ReturnType<typeof init> | null>(null);
  useEffect(() => {
    const c = init(box.current!);
    chart.current = c;
    const observer = new ResizeObserver(() => c.resize());
    observer.observe(box.current!);
    return () => {
      observer.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);
  useEffect(() => {
    const color =
      metric === "gpu"
        ? "#0aab92"
        : metric === "util"
          ? "#5179e9"
          : metric === "waiting"
            ? "#de8a32"
            : "#8465db";
    const unit = {
      gpu: " 卡",
      waiting: " 卡",
      util: "%",
      power: " W",
      cpu: " 核",
      memory: " GiB",
      machines: " 台",
      violations: " 项",
      queued: " 项",
    }[metric];
    const ink = dark ? "#9eb1c6" : "#75849a";
    chart.current?.setOption(
      {
        animation: false,
        grid: { left: 10, right: 18, top: 14, bottom: 6, containLabel: true },
        tooltip: {
          trigger: "axis",
          confine: true,
          renderMode: "richText",
          valueFormatter: (n: number) => (n == null ? "—" : n + unit),
        },
        xAxis: {
          type: "time",
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: ink, fontSize: 11, hideOverlap: true },
        },
        yAxis: {
          type: "value",
          min: 0,
          max: metric === "util" ? 100 : undefined,
          splitNumber: 4,
          axisLabel: { color: ink, fontSize: 11 },
          splitLine: {
            lineStyle: { color: dark ? "#2c3947" : "#e6ecf1", type: "dashed" },
          },
        },
        series: [
          {
            name: metricNames[metric],
            type: "line",
            showSymbol: points.length < 3,
            symbolSize: 6,
            step: metric === "gpu" || metric === "waiting" ? "end" : false,
            lineStyle: { width: 2.2 },
            color,
            areaStyle: {
              color: {
                type: "linear",
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: color + "55" },
                  { offset: 1, color: color + "05" },
                ],
              },
            },
            data: points.map((p) => [p.ts * 1000, p[metric]]),
          },
        ],
      },
      true,
    );
  }, [points, metric, dark]);
  return (
    <div
      className="plot"
      ref={box}
      role="img"
      aria-label={metricNames[metric] + "趋势"}
    />
  );
}
