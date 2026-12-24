import { ChevronDown, Network } from "lucide-react";
import { fmt, type Dashboard, type Task } from "../types";

type Capacity = Dashboard["capacity"];
type Check = NonNullable<Task["wait_check"]>;

export function PoolMetric({
  c,
  open,
  toggle,
}: {
  c: Capacity;
  open: boolean;
  toggle: () => void;
}) {
  const pool = c.pool;
  return (
    <button
      className="pool-metric"
      onClick={toggle}
      aria-expanded={open}
      aria-controls="pool-info"
    >
      <span>
        <Network />
        共享池未分配
        <ChevronDown size={14} />
      </span>
      <strong>
        {fmt(pool?.remaining_gpu)}
        {pool && <small> / {fmt(pool.total_gpu)} 卡</small>}
      </strong>
      <small>
        {pool ? "全卡空闲 " + fmt(pool.whole_nodes) + " 台" : "暂不可用"}
      </small>
    </button>
  );
}

export function PoolInfo({ c, open }: { c: Capacity; open: boolean }) {
  const p = c.pool;
  return (
    <section className="panel pool-info" id="pool-info" hidden={!open}>
      <h2>同机型共享池</h2>
      {p ? (
        <>
          <p>
            <b>实卡 {fmt(p.total_gpu)} 张</b>（{fmt(p.nodes)} 台
            {p.gpu_per_node != null && <> × {fmt(p.gpu_per_node)} 卡/台</>}） ·
            已分配 {fmt(p.allocated_gpu)} 张 · 未分配 {fmt(p.unallocated_gpu)}{" "}
            张
          </p>
          <p>
            其中 {fmt(p.eligible_nodes)} 台节点就绪、启用调度、未绑定队列且无
            GPU 故障，共有 <b>{fmt(p.remaining_gpu)} 张未分配</b>，
            {fmt(p.whole_nodes)} 台的 GPU 全部空闲。
          </p>
          {p.quota_total_gpu != null && (
            <p>
              平台可分给队列的总配额为 {fmt(p.quota_total_gpu)} 卡
              {p.oversubscription_ratio != null && (
                <>（按 {p.oversubscription_ratio} 倍超配）</>
              )}
              ，还可划拨 {fmt(p.quota_remaining_gpu)} 卡。该数值仅用于配额管理。
            </p>
          )}
        </>
      ) : (
        <p>本次未获取完整的同机型节点数据，共享池余量未知。</p>
      )}
      <p>
        本队列剩余配额为 <b>{fmt(c.remaining_gpu)} 卡</b>、
        {fmt(c.remaining_cpu, " CPU")}、
        {fmt(c.remaining_memory_gib, " GiB 内存")}。
      </p>
      <small>
        队列配额与共享池余量不能相加。能否立即调度还取决于节点分布、CPU、内存和优先级等。汇总数据无法判断其他队列是否超额。
      </small>
    </section>
  );
}

const titles = {
  pool: "共享池不足",
  fragmented: "整机不足",
  host_resources: "单机资源不足",
  queue: "队列额度不足",
  both: "两项均不足",
  unknown: "信息不足",
  no_shortfall: "未见总量缺口",
};
const labels = {
  queue_gpu: "队列 GPU（卡）",
  pool_gpu: "共享池 GPU（卡）",
  whole_nodes: "全卡空闲（台）",
  matching_nodes: "匹配规格（台）",
  cpu: "队列 CPU（核）",
  memory: "队列内存（GiB）",
};
const isShort = (check: Check) =>
  check.state === "queue" ||
  check.state === "pool" ||
  check.state === "both" ||
  check.state === "host_resources" ||
  check.state === "fragmented";
export function WaitBadge({ check }: { check: Task["wait_check"] }) {
  if (!check) return null;
  return (
    <small className={isShort(check) ? "wait-shortfall" : ""}>
      {titles[check.state]}
    </small>
  );
}
export function WaitPanel({
  check,
  policyWait,
}: {
  check: Task["wait_check"];
  policyWait?: boolean;
}) {
  if (!check) return null;
  return (
    <section className="wait-panel" aria-label="排队提示">
      <div className="between">
        <h2>排队提示</h2>
        <b className={isShort(check) ? "wait-shortfall" : ""}>
          {titles[check.state]}
        </b>
      </div>
      {check.comparisons.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>资源</th>
              <th>还需</th>
              <th>余量</th>
              <th>缺口</th>
            </tr>
          </thead>
          <tbody>
            {check.comparisons.map((row) => (
              <tr key={row.resource}>
                <td>{labels[row.resource]}</td>
                <td>{fmt(row.needed)}</td>
                <td>{fmt(row.remaining)}</td>
                <td className={row.shortfall ? "wait-shortfall" : ""}>
                  {fmt(row.shortfall)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p>
        {!check.comparisons.length
          ? "任务申请量或资源归属不完整，暂不推断排队原因。"
          : check.state === "unknown"
            ? "部分申请量或余量未知，暂时无法判断瓶颈。"
            : check.state === "host_resources"
              ? "满足卡数的物理节点仍有 CPU 或内存缺口。"
              : check.state === "fragmented"
                ? check.comparisons.some((r) => r.resource === "whole_nodes")
                  ? "共享池未分配卡数够，但全卡空闲的节点数少于任务还需的整机数。"
                  : "共享池未分配卡数够，但满足单节点卡数的物理机不足，资源存在碎片。"
                : check.state === "no_shortfall"
                  ? policyWait
                    ? "单独核对本任务未见资源缺口，排队顺序仍受上方策略限制。"
                    : "单独核对本任务未见资源缺口，仍可能受节点分布或其他调度条件影响。"
                  : "已扣除分配给该任务的资源。缺口按当前快照逐项比较，不能据此认定外组超额。"}
      </p>
      <small>仅供排查，具体原因以平台调度事件为准。</small>
    </section>
  );
}
