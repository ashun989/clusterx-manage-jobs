import { ArrowRight, ListOrdered } from "lucide-react";
import { fmt, type Dashboard, type Jump, type Task } from "../types";

export const priorities = ["NORMAL", "HIGH", "HIGHEST"];
const names = ["普通", "高", "最高"];
export function priorityLabel(value?: string | null) {
  return names[priorities.indexOf(value ?? "")] ?? (value || "未知");
}
const rules = new Map([
  [
    "BALANCED",
    [
      "均衡策略",
      "高优先级任务等待资源时，低优先级任务暂缓调度。同级按资源分配率决定顺序。",
    ],
  ],
  [
    "STRONG_PRIORITY",
    [
      "强优先级",
      "高优先级任务等待资源时，低优先级任务暂缓调度。同级严格按提交顺序调度。",
    ],
  ],
  [
    "HIGH_UTILIZATION",
    ["高分配率", "高优先级任务暂时无法匹配资源时，允许先调度低优先级任务。"],
  ],
]);
const resources = {
  queue_gpu: ["队列", " 卡"],
  pool_gpu: ["共享池", " 卡"],
  cpu: ["CPU", " 核"],
  memory: ["内存", " GiB"],
  matching_nodes: ["匹配节点", " 台"],
  whole_nodes: ["整机", " 台"],
};
function deficit(t: Task) {
  const gaps = t.wait_check?.comparisons.filter((c) => c.shortfall) ?? [];
  if (!gaps.length)
    return t.wait_check?.state === "no_shortfall"
      ? "未见资源缺口"
      : "资源缺口待核实";
  return gaps
    .map((c) => {
      const [name, unit] = resources[c.resource];
      return name + "差 " + fmt(c.shortfall, unit);
    })
    .join(" · ");
}
export const waitLabel = (t: Task) =>
  t.policy_wait?.reason === "fifo" ? "同级先到先得" : "高优先级阻塞";

type Props = { d: Dashboard; stale: boolean; jump: Jump; task?: Task };
export function Scheduling({ d, stale, jump, task }: Props) {
  const s = d.scheduling;
  const [title, rule] = rules.get(s?.strategy ?? "") ?? [
    "策略未知",
    "暂不推断优先级阻塞。",
  ];
  const note = stale
    ? "快照已过期，暂停判断阻塞。"
    : s?.status === "incomplete"
      ? "采集不完整，暂停判断阻塞。"
      : s?.status === "unknown_priority"
        ? "有排队任务优先级未知，暂停判断阻塞。"
        : "";
  const blocked =
    !note &&
    s?.status === "available" &&
    s.blocked_tasks > 0 &&
    (!task || task.policy_wait);
  const ids = new Set(blocked ? s?.blocker_ids : []);
  const leaders = d.tasks.filter((t) => ids.has(t.workload_id));
  const label = task
    ? waitLabel(task)
    : d.tasks.some((t) => t.policy_wait?.reason === "fifo")
      ? "排队顺序限制"
      : "高优先级阻塞";
  function link(t: Task) {
    return (
      <div key={t.workload_id} className="policy-leader">
        <button className="plain" onClick={() => jump({ task: t.workload_id })}>
          {t.workload_name}
        </button>
        <span>
          {priorityLabel(t.priority)}优先级 · 待分配 {fmt(t.waiting_gpu, " 卡")}{" "}
          · {deficit(t)}
        </span>
      </div>
    );
  }
  return (
    <section
      aria-label="P 弹性队列排队策略"
      className={"policy-strip panel" + (blocked ? " constrained" : "")}
    >
      <div className="policy-rule">
        <ListOrdered size={16} />
        <b>P 弹性队列 · {title}</b>
        <code>{s?.strategy ?? "—"}</code>
        <span>{rule}</span>
        {note && <strong>{note}</strong>}
      </div>
      {blocked && s && (
        <div className="policy-impact">
          <div className="policy-caption">
            <b>{label} · 策略推断</b>
            {!task && (
              <button
                className="plain"
                onClick={() =>
                  jump({ view: "tasks", fleet: "elastic", stage: "blocked" })
                }
              >
                查看受影响的 {s.blocked_tasks} 项任务 ·{" "}
                {fmt(s.blocked_gpu, " 卡")} <ArrowRight size={14} />
              </button>
            )}
          </div>
          {task && (
            <p>
              {task.policy_wait?.reason === "fifo"
                ? "同优先级有更早提交的任务仍在等待。"
                : "以下更高优先级任务仍在等待资源，本任务预计暂缓调度。"}
            </p>
          )}
          {leaders.slice(0, 1).map(link)}
          {leaders.length > 1 && (
            <details>
              <summary>另有 {leaders.length - 1} 项同级任务等待资源</summary>
              {leaders.slice(1).map(link)}
            </details>
          )}
          <small>
            根据当前排队任务和策略推断，具体原因以平台调度事件为准。
          </small>
        </div>
      )}
    </section>
  );
}
