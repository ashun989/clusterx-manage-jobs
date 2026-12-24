import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Clipboard, ExternalLink, X } from "lucide-react";
import { useDialogFocus } from "../useDialogFocus";
import { api, errorMessage } from "../api";
import { FollowActions, useSubscriptions } from "../Subscriptions";
import {
  type Detail,
  type Dashboard,
  type Jump,
  type Task,
  stages,
  fmt,
  pct,
  when,
  duration,
} from "../types";
import { Scheduling, priorityLabel } from "./Scheduling";
import { WaitPanel } from "./Pool";
import { Stage, taskKind } from "./Tasks";

function Copy({ value, label }: { value: string; label: string }) {
  const [text, set] = useState("");
  const [manual, show] = useState(false);
  return (
    <>
      <button
        className="plain"
        title={label}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(value);
            set("已复制");
            setTimeout(() => set(""), 1500);
          } catch {
            show(!manual);
          }
        }}
      >
        <Clipboard size={14} />
        {text || label}
      </button>
      {manual && (
        <textarea
          aria-label="请手动复制"
          autoFocus
          readOnly
          onFocus={(e) => e.target.select()}
          value={value}
        />
      )}
    </>
  );
}
function Logs({ t, sid }: { t: Detail; sid: string }) {
  const [selected, select] = useState(""),
    [filter, search] = useState("");
  const pod = t.placements.some((p) => p.pod === selected)
    ? selected
    : t.placements[0]?.pod;
  const [lines, setLines] = useState(100);
  const log = useQuery({
    queryKey: ["log", t.workload_id, pod, lines],
    enabled: false,
    gcTime: 0,
    retry: false,
    queryFn: ({ signal }) =>
      api<{ content: string }>(
        "/workloads/" +
          encodeURIComponent(t.workload_id) +
          "/logs?" +
          new URLSearchParams({
            snapshot_id: sid,
            worker: pod,
            lines: String(lines),
          }),
        { signal },
      ),
  });
  if (t.type !== "trainingJob" || !pod)
    return <p>当前任务没有可读的训练实例日志。</p>;
  const content = log.data?.content ?? "";
  return (
    <>
      <div className="tools">
        <select
          aria-label="日志 Worker"
          value={pod}
          onChange={(e) => select(e.target.value)}
        >
          {t.placements.map((p) => (
            <option key={p.pod}>{p.pod}</option>
          ))}
        </select>
        <select
          aria-label="日志行数"
          value={lines}
          onChange={(e) => setLines(+e.target.value)}
        >
          {[100, 500, 1000].map((n) => (
            <option key={n} value={n}>
              {n} 行
            </option>
          ))}
        </select>
        <button disabled={log.isFetching} onClick={() => void log.refetch()}>
          {log.isFetching ? "读取中…" : log.data ? "刷新日志" : "读取日志"}
        </button>
        <input
          type="search"
          placeholder="筛选日志"
          value={filter}
          onChange={(e) => search(e.target.value)}
        />
        {content && <Copy label="复制日志" value={content} />}
      </div>
      {log.error ? (
        <p role="alert">{errorMessage(log.error)}</p>
      ) : (
        log.data && (
          <pre>
            {content
              .split("\n")
              .filter((x) => x.toLowerCase().includes(filter.toLowerCase()))
              .join("\n") || "暂无匹配日志"}
          </pre>
        )
      )}
    </>
  );
}
export function Drawer({
  uid,
  d,
  stale,
  jump,
  sid,
  close,
}: {
  uid: string;
  d: Dashboard;
  stale: boolean;
  jump: Jump;
  sid: string;
  close: () => void;
}) {
  const [tab, setTab] = useState("概览");
  const box = useRef<HTMLElement>(null);
  const subs = useSubscriptions();
  useDialogFocus(box, close, !subs.panelOpen);
  const query = useQuery({
    queryKey: ["task", uid, sid],
    queryFn: ({ signal }) =>
      api<Detail>(
        "/task/" +
          encodeURIComponent(uid) +
          "?snapshot_id=" +
          encodeURIComponent(sid),
        { signal },
      ),
    retry: false,
  });
  const t = query.data;
  return (
    <div
      className="veil"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <aside
        ref={box}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label="任务详情"
      >
        <div className="between">
          <small>任务详情</small>
          <button aria-label="关闭详情" onClick={close}>
            <X size={18} />
          </button>
        </div>
        {query.error ? (
          <p role="alert">{errorMessage(query.error)}</p>
        ) : !t ? (
          <p>读取任务详情…</p>
        ) : (
          <>
            <h2>{t.workload_name}</h2>
            <div className="flex">
              <Stage stage={t.stage} />
              {t.user} · {t.group} · {taskKind(t)}
              {subs.enabled && <FollowActions workload={t} />}
            </div>
            <div className="tools">
              <Copy label="任务名" value={t.workload_name} />
              <Copy label="任务 ID" value={t.workload_id} />
              <Copy label="分享链接" value={location.href} />
              {t.console_url && (
                <a target="_blank" rel="noreferrer" href={t.console_url}>
                  平台任务 <ExternalLink size={13} />
                </a>
              )}
            </div>
            <div className="seg">
              {(t.cpu_spot
                ? ["概览", "事件"]
                : t.type === "trainingJob"
                  ? ["概览", "GPU 指标", "实例", "日志", "事件"]
                  : ["概览", "GPU 指标", "实例", "事件"]
              ).map((n) => (
                <button
                  key={n}
                  aria-pressed={tab === n}
                  onClick={() => setTab(n)}
                >
                  {n}
                </button>
              ))}
            </div>
            {tab === "概览" && (
              <>
                {t.cpu_spot && (
                  <p>CPU 闲时队列 · 资源申请单独统计，不占 P 队列配额。</p>
                )}
                {t.type === "air" && (
                  <p>推理部署按服务规格和副本数估算，实际分配以平台为准。</p>
                )}
                {t.queue_key === "elastic" && t.wait_check && (
                  <Scheduling d={d} task={t} jump={jump} stale={stale} />
                )}
                <WaitPanel
                  check={t.wait_check}
                  policyWait={!!t.policy_wait && !stale}
                />
                {t.type === "trainingJob" &&
                  t.wait_check?.comparisons.map((row) =>
                    (row.resource === "matching_nodes" ||
                      row.resource === "whole_nodes") &&
                    row.needed &&
                    t.waiting_gpu ? (
                      <a
                        className="watchlink6"
                        key={row.resource}
                        href={
                          "?view=plan&gpu=" +
                          t.waiting_gpu / row.needed +
                          "&nodes=" +
                          row.needed
                        }
                      >
                        规划尚未分配的节点 ↗
                      </a>
                    ) : null,
                  )}
                <dl>
                  {Object.entries({
                    ...(t.cpu_spot
                      ? {}
                      : {
                          "分配 / 申请":
                            t.total_gpu +
                            " / " +
                            (t.requested_gpu ?? "—") +
                            " 卡",
                          待分配: fmt(t.waiting_gpu, " 卡"),
                        }),
                    优先级: t.priority
                      ? priorityLabel(t.priority) + " · " + t.priority
                      : "未知",
                    创建时间: t.create_time && when(t.create_time),
                    启动时间: t.start_time && when(t.start_time),
                    运行时长:
                      (t.runtime_estimated ? "约 " : "") +
                      fmt(t.runtime_hours, " 小时"),
                    排队时长: duration(t.queue_age_seconds),
                    "申请 CPU": fmt(t.requested_cpu, " 核"),
                    申请内存: fmt(t.requested_memory_gib, " GiB"),
                    ...(t.resource_basis === "attributed"
                      ? {
                          "已分配 CPU": fmt(t.total_cpu, " 核"),
                          已分配内存: fmt(t.total_memory_gib, " GiB"),
                        }
                      : {}),
                    ...(t.type === "air"
                      ? {
                          副本数: fmt(t.replicas),
                          每副本实例: fmt(t.replica_size),
                          "每副本 GPU":
                            t.replicas && t.requested_gpu != null
                              ? fmt(t.requested_gpu / t.replicas, " 卡")
                              : "—",
                        }
                      : {}),
                    ...(t.cpu_spot
                      ? {}
                      : {
                          平均算力: pct(t.telemetry.gpu_compute_util_avg_pct),
                          平均显存: pct(t.telemetry.gpu_memory_util_avg_pct),
                          平均单卡功耗: fmt(t.telemetry.gpu_power_avg_w, " W"),
                          ["近 " + (t.window_hours ?? 24) + "h 算力"]: pct(
                            t.historical_util,
                          ),
                        }),
                  }).map(([k, v]) => (
                    <div key={k}>
                      <dt>{k}</dt>
                      <dd>{v ?? "—"}</dd>
                    </div>
                  ))}
                </dl>
                {t.issues.map((m, i) => (
                  <p className="notice" key={i}>
                    {m}
                  </p>
                ))}
              </>
            )}
            {tab === "GPU 指标" && (
              <>
                <p>
                  遥测覆盖 {t.telemetry.reported_gpu_count} / {t.total_gpu} 卡
                </p>
                <div className="scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>节点 / GPU</th>
                        <th>算力</th>
                        <th>显存</th>
                        <th>功耗</th>
                      </tr>
                    </thead>
                    <tbody>
                      {t.gpus.map((g, i) => (
                        <tr key={i}>
                          <td title={g.pod}>
                            {g.node} / {g.device_index ?? "—"}
                          </td>
                          <td>{pct(g.gpu_compute_util_pct)}</td>
                          <td>{pct(g.gpu_memory_util_pct)}</td>
                          <td>{fmt(g.gpu_power_w, " W")}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
            {tab === "实例" && (
              <>
                {!t.placements.length && <p>暂无实例落点</p>}
                {t.placements.map((p) => (
                  <article key={p.pod}>
                    <b>
                      {p.node} · {p.gpu} 卡 · {p.phase}
                    </b>{" "}
                    <Copy label="节点名" value={p.node} />
                    <p>{p.pod}</p>
                  </article>
                ))}
              </>
            )}
            {tab === "日志" && <Logs t={t} sid={sid} />}
            {tab === "事件" && (
              <>
                {!t.events.length && <p>暂无记录</p>}
                {t.events.map((e) => (
                  <article key={e.ts}>
                    {when(e.ts * 1000)}　
                    {stages[e.stage as Task["stage"]] ?? e.stage}　已分配{" "}
                    {e.gpu} 卡 · 待分配 {e.waiting ?? "—"} 卡
                  </article>
                ))}
              </>
            )}
          </>
        )}
      </aside>
    </div>
  );
}
