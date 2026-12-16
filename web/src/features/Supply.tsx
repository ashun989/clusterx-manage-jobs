import { useEffect, useState } from "react";
import { ArrowUpRight, ChevronDown } from "lucide-react";
import { api } from "../api";
import { type Dashboard, type Jump, fmt } from "../types";

export const labels: Record<string, string> = {
  gpu: "GPU",
  cpu: "CPU",
  memory: "内存",
  pool: "共享池总量",
  fragmented: "节点碎片",
  host_resources: "单机 CPU / 内存",
  nodes: "可用物理节点",
};
type Bin = {
  gpu: number;
  cpu: number | null;
  memory_gib: number | null;
  size: number;
  count: number;
};
type Detail = { snapshot_id: string; pool: { bins: Bin[] } };
export function HostMap({
  d,
  jump,
  gpu = 8,
}: {
  d: Dashboard;
  jump: Jump;
  gpu?: number;
}) {
  const [all, toggle] = useState(false);
  const [result, set] = useState<Detail>();
  const [failed, fail] = useState(false);
  const [index, select] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    fail(false);
    select(0);
    api<Detail>("/pool", { signal: ctrl.signal })
      .then((r) => {
        if (!ctrl.signal.aborted) {
          if (r.snapshot_id === d.snapshot_id) set(r);
          else fail(true);
        }
      })
      .catch(() => {
        if (!ctrl.signal.aborted) fail(true);
      });
    return () => ctrl.abort();
  }, [d.snapshot_id]);
  if (failed) return <p>本次节点明细不可用，请等待新快照。</p>;
  if (!result || result.snapshot_id !== d.snapshot_id)
    return <p>正在加载匿名节点分布…</p>;
  const hosts = result.pool.bins
    .flatMap((b) => Array<Bin>(b.count).fill(b))
    .filter((b) => all || b.gpu > 0);
  const b = hosts[index] ?? hosts[0];
  function describe(n: Bin) {
    if (!n.gpu) return "busy";
    if (n.cpu == null || n.memory_gib == null) return "unknown";
    if (
      !d.training_tiers.some(
        (t) =>
          n.gpu >= t.gpu && n.cpu! >= t.cpu && n.memory_gib! >= t.memory_gib,
      )
    )
      return "blocked";
    return n.size === n.gpu ? "whole" : "part";
  }
  const kinds: Record<string, string> = {
    whole: "全卡空闲",
    part: "部分空闲",
    blocked: "资源受限",
    busy: "GPU 满载",
    unknown: "待核实",
  };
  const options =
    b &&
    d.training_tiers.filter(
      (t) =>
        b.gpu >= t.gpu &&
        b.cpu != null &&
        b.cpu >= t.cpu &&
        b.memory_gib != null &&
        b.memory_gib >= t.memory_gib,
    );
  return (
    <div className="hosts6">
      <div className="line6">
        <strong>物理节点 · 每格一台</strong>
        <label>
          <input
            type="checkbox"
            checked={all}
            onChange={() => {
              toggle(!all);
              select(0);
            }}
          />{" "}
          显示满载节点
        </label>
      </div>
      <div className="hostgrid6">
        {hosts.map((n, i) => (
          <button
            key={i}
            className={describe(n)}
            onFocus={() => select(i)}
            onMouseEnter={() => select(i)}
            onClick={() => select(i)}
            aria-pressed={i === index}
            aria-label={kinds[describe(n)] + "，空闲 " + n.gpu + " 卡"}
          >
            {n.gpu}
          </button>
        ))}
      </div>
      {b ? (
        <div className="line6">
          <span>
            {kinds[describe(b)]}　余 {b.gpu}/{b.size} 卡 · {fmt(b.cpu)} 核 ·{" "}
            {fmt(b.memory_gib)} GiB
          </span>
          <span>
            可选档位　
            {options.map((t) => t.gpu + " 卡").join(" / ") ||
              (describe(b) === "unknown" ? "未知" : "无")}
          </span>
          {options.length > 0 && (
            <button
              className="plain"
              onClick={() =>
                jump({
                  view: "plan",
                  gpu: String(
                    (options.find((t) => t.gpu === gpu) ?? options.at(-1)!).gpu,
                  ),
                  nodes: "1",
                })
              }
            >
              按此规格规划 <ArrowUpRight size={14} />
            </button>
          )}
        </div>
      ) : (
        <small>没有空闲 GPU。</small>
      )}
      <small>
        格内数字为空闲卡数。节点按当前余量排序，点击或悬停查看可用规格。无法指定或预留这些节点。
      </small>
    </div>
  );
}

export function Supply({
  d,
  jump,
  stale,
}: {
  d: Dashboard;
  jump: Jump;
  stale: boolean;
}) {
  const [open, toggle] = useState(false);
  const p = d.capacity.pool,
    a = d.planning;
  if (!a) return null;
  const unavailable = stale || !d.pending_complete;
  const limiting = a.constraints.map((c) => labels[c]).join("、");
  const gap =
    a.total_standard_gpu != null && d.capacity.total_gpu > a.total_standard_gpu;
  const frag = p?.fragmented_gpu ?? 0;
  return (
    <section className="panel supply6">
      <div className="supplyrow6">
        <div>
          <span>队列 GPU 余量</span>
          <b>
            {fmt(d.capacity.remaining_gpu)}{" "}
            <small>/ {fmt(d.capacity.total_gpu)} 卡</small>
          </b>
          <small>已分配 {fmt(d.capacity.allocated_gpu)} 卡</small>
        </div>
        <div className="accent6">
          <span>标准训练余量</span>
          <b>
            {unavailable ? "—" : fmt(a.standard_gpu)} <small>卡</small>
          </b>
          <small>
            {unavailable
              ? "等待可靠采样"
              : limiting
                ? limiting + " 制约"
                : "资源信息不足"}
          </small>
        </div>
        <div>
          <span>共享池空闲</span>
          <b>
            {fmt(p?.remaining_gpu)} <small>卡</small>
          </b>
          <small>
            碎片 {fmt(p?.fragmented_gpu)} 卡
            {p?.remaining_gpu
              ? " · " + ((100 * frag) / p.remaining_gpu).toFixed(1) + "%"
              : ""}
          </small>
        </div>
        <div>
          <span>整机可用</span>
          <b>
            {unavailable ? "—" : fmt(a.usable_whole)} <small>台</small>
          </b>
          <small>全卡空闲 {fmt(p?.whole_nodes)} 台</small>
        </div>
        <button className="primary6" onClick={() => jump({ view: "plan" })}>
          规划训练 <ArrowUpRight size={16} />
        </button>
      </div>
      <div className="strip6">
        {p && (
          <div aria-hidden="true">
            {[
              p.whole_nodes,
              p.fragmented_nodes,
              p.busy_nodes,
              p.excluded_nodes,
            ].map((v, i) => (
              <i key={i} style={{ flex: v }} />
            ))}
          </div>
        )}
        <div className="line6">
          <span>
            {p ? (
              <>
                {fmt(p.nodes)} 台同机型 · 全空 {p.whole_nodes} · 部分空闲{" "}
                {p.fragmented_nodes} · 满载 {p.busy_nodes} · 已排除{" "}
                {p.excluded_nodes} · 资源受限 {fmt(a.blocked_nodes)}
              </>
            ) : (
              "共享池暂不可用"
            )}
          </span>
          {p && (
            <button
              className="plain"
              aria-expanded={open}
              onClick={() => toggle(!open)}
            >
              节点分布 <ChevronDown size={14} />
            </button>
          )}
        </div>
        {gap && !unavailable && (
          <small>
            按 CPU 和内存总额折算，标准训练最多对应 {a.total_standard_gpu}{" "}
            卡，低于 GPU 总配额 {d.capacity.total_gpu} 卡。当前余量为估算值。
          </small>
        )}
        {p && open && !unavailable && <HostMap d={d} jump={jump} />}
      </div>
    </section>
  );
}
