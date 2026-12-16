import { useState } from "react";
import { Users, ChevronRight } from "lucide-react";
import { type Dashboard, pct, fmt, type Jump } from "../types";
type People = {
  d: Dashboard;
  me: string;
  active: boolean;
  onActive: (a: boolean) => void;
  jump: Jump;
};
export function Options({ d, active }: { d: Dashboard; active: boolean }) {
  const enabled = new Set(
    d.users.filter((u) => !active || u.workload_count).map((u) => u.user),
  );
  return d.groups.map((g) => {
    const names = g.members.filter((n) => enabled.has(n));
    return names.length ? (
      <optgroup key={g.group} label={g.group}>
        {names.map((n) => (
          <option key={n}>{n}</option>
        ))}
      </optgroup>
    ) : null;
  });
}
function Range({ active, onActive }: Pick<People, "active" | "onActive">) {
  return (
    <select
      aria-label="成员范围"
      value={active ? "active" : "all"}
      onChange={(e) => onActive(e.target.value === "active")}
    >
      <option value="all">全部成员</option>
      <option value="active">仅活跃成员</option>
    </select>
  );
}
export function Account({
  d,
  me,
  active,
  onActive,
  jump,
  choose,
}: People & { choose: (u: string) => void }) {
  const user = d.users.find((u) => u.user === me && me !== "unknown");
  const group = d.groups.find((g) => g.group === user?.group);
  const left =
    group?.gpu_quota == null ? null : group.gpu_quota - group.allocated_gpu;
  return (
    <section className="panel account">
      <div className="flex">
        <div className="avatar">
          {user ? me.slice(0, 2).toUpperCase() : <Users size={18} />}
        </div>
        <b>我的用量</b>
      </div>
      <div className="flex">
        <Range active={active} onActive={onActive} />
        <select
          aria-label="选择我的账号"
          value={user && (!active || user.workload_count) ? me : ""}
          onChange={(e) => choose(e.target.value)}
        >
          <option value="">
            {user && active ? me + "（已选）" : "选择集群账号"}
          </option>
          <Options d={d} active={active} />
        </select>
      </div>
      {user && group ? (
        <>
          <button
            className="plain stat"
            onClick={() => jump({ view: "tasks", user: me })}
          >
            <small>个人用量 · {user.workload_count} 个任务</small>
            <strong>{user.allocated_gpu} 卡</strong>
          </button>
          <div className="stat">
            <small>{group.group} · 组内用量</small>
            <strong>
              {group.allocated_gpu} / {group.gpu_quota ?? "不限"} 卡
            </strong>
          </div>
          <div className="stat">
            <small>
              {d.pending_complete ? "组内目标余量" : "估算余量 · 待核实"}
            </small>
            <strong>
              {left == null ? "不限" : Math.max(0, left) + " 卡"}{" "}
              {left != null && left < 0 && <em>共享 {-left} 卡</em>}
            </strong>
          </div>
          <button
            className="tint"
            onClick={() => jump({ view: "members", group: group.group })}
          >
            查看本组 <ChevronRight size={14} />
          </button>
          <button className="plain" onClick={() => jump({ view: "plan" })}>
            规划训练 <ChevronRight size={14} />
          </button>
          <div className="mine-details">
            <span>
              训练 {user.usage.training_gpu} 卡　推理 {user.usage.inference_gpu}{" "}
              卡　开发机 {user.usage.machines} 台
            </span>
            <span>
              闲时申请 {fmt(user.usage.spot_cpu, " 核")} /{" "}
              {fmt(user.usage.spot_memory, " GiB")}
            </span>
            <button
              className="plain"
              onClick={() => jump({ view: "tasks", user: me, stage: "queue" })}
            >
              排队 {user.usage.waiting}
            </button>
            <button
              className="plain"
              onClick={() => jump({ view: "tasks", user: me, stage: "limits" })}
            >
              超限 {user.usage.violations}
            </button>
            {["24h", "7d"].map((range) => (
              <button
                className="plain"
                key={range}
                onClick={() => jump({ view: "history", user: me, range })}
              >
                近 {range} 用量
              </button>
            ))}
          </div>
        </>
      ) : (
        <small>
          选择账号查看个人用量、所属组和剩余额度。选择仅保存在本机。
        </small>
      )}
    </section>
  );
}
export function Members({
  d,
  me,
  active,
  onActive,
  jump,
  group,
}: People & { group: string }) {
  const [search, setSearch] = useState("");
  const groups = d.groups
    .filter((g) => !group || g.group === group)
    .map((g) => ({
      ...g,
      rows: d.users
        .filter(
          (u) =>
            u.group === g.group &&
            u.user !== "unknown" &&
            (!active || u.workload_count) &&
            [u.user, u.group]
              .join(" ")
              .toLowerCase()
              .includes(search.toLowerCase()),
        )
        .sort((a, b) => b.allocated_gpu - a.allocated_gpu),
    }))
    .filter((g) => !search || g.rows.length);
  return (
    <>
      <div className="tools">
        <h2>成员目录</h2>
        <input
          aria-label="查找成员"
          placeholder="查找成员或分组"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Range active={active} onActive={onActive} />
        <select
          aria-label="选择分组"
          value={group}
          onChange={(e) => jump({ view: "members", group: e.target.value })}
        >
          <option value="">全部分组</option>
          {d.groups.map((g) => (
            <option key={g.group}>{g.group}</option>
          ))}
        </select>
      </div>
      {groups.map((g) => (
        <details open key={g.group} className="panel roster">
          <summary>
            <strong>{g.group}</strong>{" "}
            <small>
              {g.rows.length} / {g.members.length} 人
            </small>{" "}
            <span>
              组内用量 {g.allocated_gpu} / {g.gpu_quota ?? "不限"} 卡　
              {!d.pending_complete
                ? "待核实"
                : g.extra_gpu
                  ? "共享 " + g.extra_gpu + " 卡"
                  : g.gpu_quota != null
                    ? "余 " + (g.gpu_quota - g.allocated_gpu) + " 卡"
                    : ""}
            </span>
          </summary>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  {[
                    "成员",
                    "任务",
                    "使用 GPU",
                    "训练",
                    "推理",
                    "开发机",
                    "闲时 CPU",
                    "闲时内存",
                    "等待 GPU",
                    "算力利用率",
                    "",
                  ].map((t) => (
                    <th key={t}>{t}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {g.rows.map((u) => (
                  <tr key={u.user}>
                    <td>
                      <button
                        className="plain"
                        onClick={() => jump({ view: "tasks", user: u.user })}
                      >
                        {u.user} {u.user === me ? "· 我" : ""}
                      </button>
                    </td>
                    <td>
                      {u.workload_count ||
                        (d.pending_complete ? "暂无任务" : "待核实")}
                    </td>
                    <td>{u.allocated_gpu} 卡</td>
                    <td>{u.usage.training_gpu} 卡</td>
                    <td>{u.usage.inference_gpu} 卡</td>
                    <td>
                      {u.usage.machines} 台 · {u.usage.development_gpu} 卡
                    </td>
                    <td>{fmt(u.usage.spot_cpu, " 核")}</td>
                    <td>{fmt(u.usage.spot_memory, " GiB")}</td>
                    <td>{d.pending_complete ? u.waiting_gpu : "—"}</td>
                    <td>{pct(u.telemetry.gpu_compute_util_avg_pct)}</td>
                    <td>
                      <button
                        className="plain"
                        onClick={() => jump({ view: "history", user: u.user })}
                      >
                        历史用量 →
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!g.rows.length && <p className="empty">没有符合条件的成员</p>}
          <div className="tools">
            <button onClick={() => jump({ view: "tasks", group: g.group })}>
              本组任务
            </button>
            <button onClick={() => jump({ view: "history", group: g.group })}>
              本组历史
            </button>
          </div>
        </details>
      ))}
      {!groups.length && <p className="empty">没有符合条件的成员</p>}
    </>
  );
}
