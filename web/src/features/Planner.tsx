import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Clipboard, ArrowRight } from "lucide-react";
import { type Dashboard, type Jump, fmt } from "../types";
import { api } from "../api";
import { Options } from "./Members";
import { labels, HostMap } from "./Supply";
import { CapacityWatch } from "./CapacityWatch";

type Props = {
  d: Dashboard;
  f: Record<string, string>;
  me: string;
  jump: Jump;
  choose: (name: string) => void;
  stale: boolean;
};
type Result = {
  fits: boolean | null;
  flags: string;
  checks: {
    resource: string;
    need: number;
    remaining: number | null;
    shortfall: number | null;
  }[];
  group: {
    name: string;
    current: number;
    after: number;
    quota: number | null;
    over: number | null;
    personal: number;
    other_waiting: number;
  } | null;
  alternatives: { nodes: number; gpu: number }[];
};
export function Planner({ d, f, me, choose, jump, stale }: Props) {
  const tiers = d.planning?.tiers ?? [];
  const t = tiers.find((x) => x.gpu === Number(f.gpu)) ?? tiers.at(-1);
  const [value, set] = useState(f.nodes ?? "1"),
    [copied, copy] = useState("");
  useEffect(() => set(f.nodes ?? "1"), [f.nodes]);
  const n = Number(value),
    gpu = t?.gpu;
  const valid = Number.isInteger(n) && n >= 1 && n <= 5000;
  const uncertain = stale || !d.pending_complete;
  const enabled = valid && !!t && !uncertain;
  const query = useQuery({
    queryKey: ["estimate", d.snapshot_id, n, gpu, me],
    enabled,
    queryFn: ({ signal }) =>
      api<Result>("/planning/estimate", {
        method: "POST",
        signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          nodes: n,
          gpu,
          user: me || null,
          snapshot_id: d.snapshot_id,
        }),
      }),
    gcTime: 60000,
  });
  if (!t) return <p>暂无可用规格</p>;
  const plan = enabled ? query.data : null;
  const group = plan?.group;
  const select = (g: number, count: number) => {
    set(String(count));
    copy("");
    jump({ view: "plan", gpu: String(g), nodes: String(count) }, true);
  };
  const history = {
    view: "history",
    mode: "capacity",
    gpu: String(gpu),
    nodes: String(valid ? n : 1),
  };
  return (
    <>
      <section className="panel pad6">
        <div className="line6">
          <h2>
            每节点固定规格 <small>{t.machine_type}</small>
          </h2>
          <select
            aria-label="规划账号"
            value={me}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">选择账号，估算组内用量</option>
            <Options d={d} active={false} />
          </select>
        </div>
        <div className="tiergrid6">
          {tiers.map((r) => (
            <button
              key={r.gpu}
              aria-pressed={r === t}
              onClick={() => select(r.gpu, valid ? n : 1)}
            >
              <strong>{r.gpu} 卡</strong>
              <span>
                {r.cpu} 核 · {r.memory_gib} GiB
              </span>
              <b>可容纳 {uncertain ? "—" : fmt(r.fits)} 节点</b>
              <small>
                队列 {uncertain ? "—" : fmt(r.queue_nodes)} · 共享池{" "}
                {uncertain ? "—" : fmt(r.pool_nodes)}
              </small>
            </button>
          ))}
        </div>
        <small>
          每个节点占用一台不同的物理机，各档位独立估算。共享池按单机 GPU、CPU
          和内存同时匹配。
        </small>
      </section>
      <div className="plan6">
        <section className="panel pad6">
          <div className="line6">
            <h2>申请预览</h2>
            <label>
              节点数{" "}
              <input
                type="number"
                min={1}
                max={5000}
                step={1}
                value={value}
                aria-invalid={!valid}
                onChange={(e) => {
                  set(e.target.value);
                  copy("");
                }}
              />
            </label>
          </div>
          {valid ? (
            <>
              <div className="request6">
                <b>{n * t.gpu} GPU</b>
                <span>
                  {fmt(n * t.cpu)} 核 · {fmt(n * t.memory_gib)} GiB
                </span>
              </div>
              <div className="line6">
                <code>
                  --num-nodes {n} --gpus-per-task {t.gpu}
                </code>
                <button
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(
                        "--num-nodes " + n + " --gpus-per-task " + t.gpu,
                      );
                      copy("已复制");
                    } catch {
                      copy("请选中参数复制");
                    }
                  }}
                >
                  <Clipboard size={14} />
                  {copied || "复制参数"}
                </button>
              </div>
              <small>
                用于 clusterx-exec，CPU
                和内存自动补齐。这里只估算容量，不提交任务。
              </small>
              <div aria-live="polite">
                {plan ? (
                  <>
                    <h3 className={plan.fits ? "ok6" : "warn6"}>
                      {plan.fits == null
                        ? "可用容量待核实"
                        : plan.fits
                          ? "当前资源满足估算条件"
                          : "当前存在资源缺口"}
                    </h3>
                    <table>
                      <thead>
                        <tr>
                          <th>资源</th>
                          <th>需要</th>
                          <th>剩余</th>
                          <th>缺口</th>
                        </tr>
                      </thead>
                      <tbody>
                        {plan.checks.map((x) => (
                          <tr key={x.resource}>
                            <td>
                              {labels[x.resource]}
                              {x.resource === "memory"
                                ? " (GiB)"
                                : x.resource === "pool"
                                  ? " (卡)"
                                  : ""}
                            </td>
                            <td>{fmt(x.need)}</td>
                            <td>{fmt(x.remaining)}</td>
                            <td className={x.shortfall ? "warn6" : ""}>
                              {fmt(x.shortfall)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {!plan.fits && plan.alternatives.length > 0 && (
                      <>
                        <h3>当前可尝试的组合</h3>
                        <div className="line6">
                          {plan.alternatives.map((r) => (
                            <button
                              key={r.gpu}
                              onClick={() => select(r.gpu, r.nodes)}
                            >
                              {r.nodes} × {r.gpu} 卡 · 共 {r.gpu * r.nodes} 卡
                            </button>
                          ))}
                        </div>
                        <small>
                          变更规模前请确认训练脚本支持对应的并行方式。
                        </small>
                      </>
                    )}
                  </>
                ) : (
                  <p>
                    {uncertain
                      ? "采样过期或归属不完整，暂停估算。"
                      : query.isError
                        ? "无法获取同一快照的规划结果，请刷新。"
                        : "正在估算…"}
                  </p>
                )}
              </div>
              <small>
                未预留资源。平台优先级、任务竞争和调度约束均可能影响启动。
              </small>
              <button className="plain" onClick={() => jump(history)}>
                查看此规格历史满足率 <ArrowRight size={14} />
              </button>
            </>
          ) : (
            <p>请输入 1 至 5000 的整数节点数。</p>
          )}
        </section>
        <div className="side6">
          <section className="panel pad6">
            <h2>组内用量预估</h2>
            {group ? (
              <>
                <div className="request6">
                  <b>
                    {group.current} → {group.after} 卡
                  </b>
                  <span>
                    {group.name} · 软配额 {group.quota ?? "不限"}
                  </span>
                </div>
                <p>
                  个人 {group.personal} → {group.personal + n * t.gpu} 卡 ·
                  其他组等待 {group.other_waiting} 卡
                </p>
                <small>
                  {group.over
                    ? "预计共享 " +
                      group.over +
                      " 卡。请关注其他组的排队压力，必要时协调。"
                    : "未超过本组软配额。"}
                </small>
              </>
            ) : (
              <p>
                {me
                  ? "当前无法估算组内用量"
                  : "选择账号后可查看个人和所属组的变化。"}
              </p>
            )}
            <button
              className="plain"
              onClick={() =>
                jump({ view: "tasks", fleet: "elastic", stage: "gpu_queue" })
              }
            >
              当前 P 队列等待 {fmt(d.capacity.waiting_gpu)} 卡{" "}
              <ArrowRight size={14} />
            </button>
          </section>
          {valid && <CapacityWatch nodes={n} gpu={t.gpu} me={me} />}
        </div>
      </div>
      {d.capacity.pool && !uncertain && (
        <section className="panel pad6">
          <HostMap d={d} jump={jump} gpu={t.gpu} />
        </section>
      )}
    </>
  );
}
