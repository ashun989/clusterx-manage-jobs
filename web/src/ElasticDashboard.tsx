import { useEffect, useState } from "react";
import { AdminPanel } from "./AdminPanel";
import {
  FollowActions,
  SubscriptionsProvider,
  useSubscriptions,
} from "./Subscriptions";
import { useMonitorData } from "./useMonitorData";
import type { HistoryPoint, Snapshot, Workload } from "./types";
import { api, errorMessage } from "./api";
import "./elastic.css";

const explain = (code: string | undefined, fallback: string) =>
  (
    ({
      "utilization.low_gpu_activity":
        "历史 GPU 计算、显存或功耗偏低，请检查任务是否仍在有效运行。",
      "runtime.development.one_gpu_limit": "单卡开发机运行时间已超过组内时限。",
      "resource.development.gpu_limit": "开发机 GPU 数量超过组内上限。",
      "resource.development.cpu_limit": "开发机 CPU 数量超过组内上限。",
      "resource.development.memory_limit": "开发机内存超过组内上限。",
    }) as Record<string, string>
  )[code ?? ""] ?? fallback;
const stages = {
  WAITING: "等资源",
  PARTIAL: "部分分配",
  STARTING: "启动中",
  RUNNING: "运行中",
  TERMINATING: "释放中",
};
export type Task = Workload & {
  stage: keyof typeof stages;
  status: string;
  requested_gpu: number | null;
  waiting_gpu: number | null;
  worker_phases: Record<string, number>;
};
type Group = {
  group: string;
  allocated_gpu: number;
  waiting_gpu: number;
  gpu_quota: number | null;
  extra_gpu: number;
  status: string;
  members: string[];
};
export type Queue = Omit<
  Snapshot,
  | "users"
  | "workloads"
  | "pending_workloads"
  | "groups"
  | "schema_version"
  | "capacity"
> & {
  schema_version: 3;
  groups: Group[];
  users: {
    user: string;
    group: string;
    allocated_gpu: number;
    waiting_gpu: number;
    workload_count: number;
  }[];
  workloads: Task[];
  pending_workloads: Task[];
  pending_complete: boolean;
  capacity: {
    total_gpu: number;
    allocated_gpu: number;
    remaining_gpu: number;
    waiting_gpu: number;
  };
};
const numberOrNull = (v: unknown) => (typeof v === "number" ? v : null);
const pct = (n?: number | null) => (n == null ? "—" : n.toFixed(1) + "%");
const time = (s: string) =>
  new Date(s).toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
  });
const sum = (rows: Task[], key: "total_gpu" | "waiting_gpu") =>
  rows.reduce((n, t) => n + (t[key] ?? 0), 0);
const colors = [
  "#28ba9c",
  "#6594ed",
  "#aa83df",
  "#dc9256",
  "#54abcf",
  "#afbd65",
  "#da7da4",
  "#8498b7",
];

function Trend({ points, total }: { points: HistoryPoint[]; total: number }) {
  const [index, setIndex] = useState<number>();
  const data = points.filter((p) => p.allocated_gpu != null);
  if (data.length < 2)
    return (
      <div className="eq-empty">正在积累历史数据，下一次采集后显示趋势</div>
    );
  const ts = data.map((p) => Date.parse(p.generated_at));
  const x = (i: number) =>
    (1000 * (ts[i] - ts[0])) / Math.max(1, ts.at(-1)! - ts[0]);
  const y = (i: number) =>
    100 - (100 * data[i].allocated_gpu!) / Math.max(1, total);
  const line = data.map((_, i) => x(i) + "," + y(i)).join(" ");
  const i = Math.min(index ?? data.length - 1, data.length - 1);
  return (
    <div className="eq-trend">
      <span>
        {time(data[i].generated_at)} · {data[i].allocated_gpu} 卡 · 算力利用率{" "}
        {pct(data[i].gpu_compute_util_avg_pct)}
      </span>
      <svg
        role="img"
        aria-label="队列 GPU 分配量趋势"
        viewBox="0 0 1000 100"
        preserveAspectRatio="none"
        onPointerLeave={() => setIndex(undefined)}
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect(),
            target = ((e.clientX - box.left) * 1000) / box.width;
          setIndex(
            data.reduce(
              (best, _, j) =>
                Math.abs(x(j) - target) < Math.abs(x(best) - target) ? j : best,
              0,
            ),
          );
        }}
      >
        <defs>
          <linearGradient id="gpuFill" x1="0" y1="0" x2="0" y2="1">
            <stop stopColor="currentColor" stopOpacity=".26" />
            <stop offset="1" stopColor="currentColor" stopOpacity=".02" />
          </linearGradient>
        </defs>
        {[25, 50, 75].map((h) => (
          <path
            key={h}
            d={"M0 " + h + " h1000"}
            stroke="var(--line)"
            strokeDasharray="4 4"
          />
        ))}
        <polygon points={"0,100 " + line + " 1000,100"} fill="url(#gpuFill)" />
        <polyline
          points={line}
          fill="none"
          vectorEffect="non-scaling-stroke"
          stroke="currentColor"
          strokeWidth="2.2"
        />
        <path
          d={"M" + x(i) + " 0v100"}
          stroke="currentColor"
          strokeDasharray="4 3"
        />
      </svg>
      <div>
        <span>{time(data[0].generated_at)}</span>
        <span>{time(data.at(-1)!.generated_at)}</span>
      </div>
    </div>
  );
}

function Logs({ task, snapshotId }: { task: Task; snapshotId: string }) {
  const [log, setLog] = useState(""),
    [busy, setBusy] = useState(false);
  const [worker, setWorker] = useState(task.placements[0]?.pod ?? "");
  async function fetchLog() {
    setBusy(true);
    try {
      const query = new URLSearchParams({
        snapshot_id: snapshotId,
        worker,
        lines: "100",
      });
      const result = await api<{ content: string }>(
        "/workloads/" + encodeURIComponent(task.workload_id) + "/logs?" + query,
      );
      setLog(result.content || "暂无日志");
    } catch (e) {
      setLog(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <select
        aria-label="日志 Worker"
        value={worker}
        onChange={(e) => {
          setWorker(e.target.value);
          setLog("");
        }}
        disabled={busy}
      >
        {task.placements.map((p) => (
          <option key={p.pod}>{p.pod}</option>
        ))}
      </select>
      <button disabled={busy || !worker} onClick={() => void fetchLog()}>
        {busy ? "读取中…" : "查看最近 100 行"}
      </button>
      {log && <pre>{log}</pre>}
    </>
  );
}

function TaskDetails({ t, snapshotId }: { t: Task; snapshotId: string }) {
  const subs = useSubscriptions();
  return (
    <details className="eq-task">
      <summary>
        <span className="eq-name">
          <b title={t.workload_name}>{t.workload_name}</b>
          <small>
            {t.user}　/　{t.group}　·　
            {t.type === "aid" ? "开发机" : t.type === "air" ? "部署" : "训练"}
          </small>
        </span>
        <span>
          <em data-stage={t.stage}>{stages[t.stage]}</em>
        </span>
        <span>
          <b>{t.total_gpu}</b> / {t.requested_gpu ?? "—"}
        </span>
        <span>{t.waiting_gpu ?? "—"}</span>
        <span>{pct(t.telemetry.gpu_compute_util_avg_pct)}</span>
        <span>
          {t.telemetry.gpu_power_avg_w == null
            ? "—"
            : Math.round(t.telemetry.gpu_power_avg_w) + " W"}
        </span>
      </summary>
      <div className="eq-detail">
        <div className="eq-tools">
          <strong>平台状态 {t.status}</strong>
          {t.create_time && (
            <span>
              创建于 {new Date(t.create_time).toLocaleString("zh-CN")}
            </span>
          )}
          {t.queue_age_seconds != null && (
            <span>已等待 {Math.floor(t.queue_age_seconds / 60)} 分钟</span>
          )}
          {t.console_url && (
            <a href={t.console_url} target="_blank" rel="noreferrer">
              打开平台任务 ↗
            </a>
          )}
          {subs.enabled && (
            <>
              <span>邮件提醒</span>
              <FollowActions workload={t} />
            </>
          )}
        </div>
        <p>
          已分配 {t.total_gpu} 卡　待分配 {t.waiting_gpu ?? "—"} 卡　计算利用率{" "}
          {pct(t.telemetry.gpu_compute_util_avg_pct)}　单卡功耗{" "}
          {t.telemetry.gpu_power_avg_w == null
            ? "—"
            : Math.round(t.telemetry.gpu_power_avg_w) + " W"}
        </p>
        <p>
          CPU {t.total_cpu ?? "—"} 核　内存 {t.total_memory_gib ?? "—"}{" "}
          GiB　显存利用率 {pct(t.telemetry.gpu_memory_util_avg_pct)}　遥测覆盖{" "}
          {t.telemetry.reported_gpu_count}/{t.total_gpu} 卡
        </p>
        <p>
          优先级 {t.priority ?? "—"}　运行时间{" "}
          {t.runtime_hours == null
            ? "—"
            : (t.runtime_estimated ? "约 " : "") + t.runtime_hours + " 小时"}
          　近 {t.historical_telemetry?.window_hours ?? 24}h 平均计算利用率{" "}
          {pct(t.historical_telemetry?.gpu_compute_util_avg_pct)}
        </p>
        {t.policy_findings?.map((f, i) => (
          <p key={i}>{explain(f.code, f.message)}</p>
        ))}
        {t.placements.length > 0 && (
          <details>
            <summary>查看实际落点 · {t.placements.length} 个实例</summary>
            {t.placements.map((p) => (
              <details key={p.pod}>
                <summary>
                  {p.node}　{p.pod}　{p.gpu} 卡　{p.phase}
                </summary>
                {(t.gpus ?? [])
                  .filter((card) => card.node === p.node && card.pod === p.pod)
                  .map((card, i) => (
                    <p key={i}>
                      GPU {card.device_index ?? i}　计算{" "}
                      {pct(numberOrNull(card.gpu_compute_util_pct))}　显存{" "}
                      {pct(numberOrNull(card.gpu_memory_util_pct))}　功耗{" "}
                      {card.gpu_power_w ?? "—"} W
                    </p>
                  ))}
              </details>
            ))}
          </details>
        )}
        {t.type === "trainingJob" && t.placements.length > 0 && (
          <Logs task={t} snapshotId={snapshotId} />
        )}
      </div>
    </details>
  );
}

export function Usage({ snapshot: s }: { snapshot: Queue }) {
  const all = [...s.pending_workloads, ...s.workloads].sort(
    (a, b) =>
      (b.waiting_gpu ?? 0) - (a.waiting_gpu ?? 0) || b.total_gpu - a.total_gpu,
  );
  const key = "pt-monitor:user:" + s.queue;
  const [account, setMe] = useState(() => localStorage.getItem(key) ?? "");
  const [activeOnly, setActiveOnly] = useState(false);
  const [group, setGroup] = useState(""),
    [requestedPerson, setPerson] = useState(""),
    [filter, setFilter] = useState(""),
    [q, setQ] = useState("");
  const groups = [...s.groups].sort(
    (a, b) =>
      b.allocated_gpu - a.allocated_gpu || a.group.localeCompare(b.group),
  );
  const selected = groups.find((g) => g.group === group);
  const users = new Map(
    s.users.filter((u) => u.user !== "unknown").map((u) => [u.user, u]),
  );
  const mine = users.get(account);
  const me = mine?.user ?? "";
  const ownGroup = groups.find((g) => g.group === mine?.group);
  const visible = (name: string) =>
    users.has(name) && (!activeOnly || !!users.get(name)?.workload_count);
  const person = visible(requestedPerson) ? requestedPerson : "";
  const options = groups.map((g) => {
    const names = g.members.filter(visible);
    return names.length ? (
      <optgroup key={g.group} label={g.group}>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </optgroup>
    ) : null;
  });
  const members = selected?.members.filter(visible) ?? [];
  useEffect(() => {
    if (!person && requestedPerson) setPerson("");
  }, [person, requestedPerson]);
  const rows = all.filter(
    (t) =>
      (!person || t.user === person) &&
      (!group || t.group === group) &&
      (!filter || t.stage === filter) &&
      [
        t.workload_name,
        t.user,
        t.group,
        t.resource_name,
        ...t.placements.map((p) => p.node),
      ]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  function scope(g = "", u = "") {
    setPerson(u);
    setGroup(g);
    setQ("");
    setFilter("");
  }
  function choose(name: string) {
    setMe(name);
    localStorage.setItem(key, name);
    scope("", name);
  }
  const left =
    ownGroup?.gpu_quota == null
      ? null
      : ownGroup.gpu_quota - ownGroup.allocated_gpu;
  return (
    <>
      <section className="eq-panel eq-me">
        <div>
          <b>我的用量</b>
          <small>选择仅保存在此浏览器</small>
        </div>
        <div className="eq-tools">
          <select
            aria-label="成员范围"
            value={activeOnly ? "active" : "all"}
            onChange={(e) => setActiveOnly(e.target.value === "active")}
          >
            <option value="all">全部成员</option>
            <option value="active">仅活跃成员</option>
          </select>
          <select
            aria-label="选择我的账号"
            value={visible(me) ? me : ""}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">
              {me && !visible(me) ? me + "（已选）" : "选择集群账号"}
            </option>
            {options}
          </select>
        </div>
        {mine && ownGroup ? (
          <>
            <div>
              <b>{mine.allocated_gpu} 卡</b>
              <small>
                {mine.workload_count} 个任务 · 待分配{" "}
                {s.pending_complete ? mine.waiting_gpu : "—"} 卡
              </small>
            </div>
            <div>
              <b>
                {ownGroup.group} · 组内用量 {ownGroup.allocated_gpu}
                {ownGroup.gpu_quota != null && " / " + ownGroup.gpu_quota} 卡
              </b>
              <small>
                {!s.pending_complete ? (
                  <>
                    <span>明细待核实</span>
                    {left != null &&
                      " · 按已归属任务估算余量 " + Math.max(0, left) + " 卡"}
                  </>
                ) : left == null ? (
                  "无可用组目标"
                ) : (
                  <>
                    组内目标余量 {Math.max(0, left)} 卡
                    {left < 0 && (
                      <>
                        {" "}
                        · <span>共享使用 {-left} 卡</span>
                      </>
                    )}
                  </>
                )}
              </small>
            </div>
            <div className="eq-tools eq-me-actions">
              <button
                aria-pressed={group === ownGroup.group && !person}
                onClick={() => scope(ownGroup.group)}
              >
                查看本组
              </button>
              <button
                aria-pressed={person === me}
                onClick={() => {
                  if (!visible(me)) setActiveOnly(false);
                  scope("", person === me ? "" : me);
                }}
              >
                {person === me ? "查看全部" : "只看我的"}
              </button>
            </div>
          </>
        ) : (
          <span>
            选择账号查看个人用量和组内剩余额度，点击组名查看成员明细。
          </span>
        )}
      </section>
      <div className="eq-columns">
        <section className="eq-panel eq-groups">
          <h2>
            组内共享 <small>已分配 / 软配额</small>
          </h2>
          {groups.map((g, i) => (
            <button
              key={g.group}
              aria-pressed={group === g.group}
              onClick={() => scope(group === g.group ? "" : g.group)}
            >
              <span>
                <strong>{g.group}</strong>
                <b>
                  {g.allocated_gpu} / {g.gpu_quota ?? "不限"}
                </b>
              </span>
              <span className="eq-bar">
                <i
                  style={{
                    background: colors[i % colors.length],
                    width:
                      Math.min(
                        100,
                        (g.allocated_gpu /
                          Math.max(1, g.gpu_quota ?? s.capacity.total_gpu)) *
                          100,
                      ) + "%",
                  }}
                />
              </span>
              <span>
                <small>
                  {g.members.length} 人 · 待分配{" "}
                  {s.pending_complete ? g.waiting_gpu : "—"} 卡
                </small>
                <small className={g.status === "coordinate" ? "eq-warn" : ""}>
                  {g.status === "unknown"
                    ? "待核实"
                    : g.status === "coordinate"
                      ? "请协调"
                      : g.extra_gpu
                        ? "共享 " + g.extra_gpu + " 卡"
                        : g.gpu_quota != null
                          ? "余 " + (g.gpu_quota - g.allocated_gpu) + " 卡"
                          : "无上限"}
                </small>
              </span>
            </button>
          ))}
        </section>
        <section className="eq-panel eq-results">
          <div className="eq-title">
            <h2>
              {selected?.group || person || "全部任务"}{" "}
              <small>
                {rows.length} 项 · 已分配 {sum(rows, "total_gpu")} 卡
              </small>
            </h2>
            {(person || group || filter || q) && (
              <button onClick={() => scope()}>清除筛选</button>
            )}
          </div>
          <div className="eq-tools">
            <input
              type="search"
              aria-label="搜索任务"
              placeholder="搜索任务、账号、组或节点"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <select
              aria-label="按账号筛选"
              value={person}
              onChange={(e) => scope("", e.target.value)}
            >
              <option value="">全部账号</option>
              {options}
            </select>
            <select
              aria-label="按状态筛选"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">全部状态</option>
              {Object.entries(stages).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </div>
          {selected && (
            <div className="eq-members" role="group" aria-label="组内成员">
              {members.map((name) => {
                const u = users.get(name)!;
                return (
                  <button
                    key={name}
                    aria-pressed={person === name}
                    onClick={() => scope(group, person === name ? "" : name)}
                  >
                    <strong>{name}</strong> · {u.allocated_gpu} 卡
                    <small>
                      {!s.pending_complete
                        ? "明细待核实"
                        : u.workload_count
                          ? u.workload_count +
                            " 个任务 · 待分配 " +
                            u.waiting_gpu +
                            " 卡"
                          : "暂无任务"}
                    </small>
                  </button>
                );
              })}
              {!members.length && (
                <small>{activeOnly ? "暂无活跃成员" : "暂无已识别成员"}</small>
              )}
            </div>
          )}
          <div className="eq-head">
            <span>任务 / 成员</span>
            <span>进度</span>
            <span>分配 / 申请</span>
            <span>待分配</span>
            <span>计算利用率</span>
            <span>单卡功耗</span>
          </div>
          {rows.map((t) => (
            <TaskDetails key={t.workload_id} t={t} snapshotId={s.snapshot_id} />
          ))}
          {!rows.length && <p className="eq-empty">当前范围没有任务</p>}
          <p className="eq-note">
            展开任务查看实例与日志。启动中和释放中仍占用的卡计入分配量，仅未分配的
            GPU 计入等待需求。
          </p>
        </section>
      </div>
    </>
  );
}

function Dashboard() {
  const [range, setRange] = useState(21600),
    [admin, setAdmin] = useState(false);
  const [theme, setTheme] = useState(
    () => localStorage.getItem("pt-monitor:theme") || "light",
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("pt-monitor:theme", theme);
  }, [theme]);
  const d = useMonitorData(range);
  const s = d.snapshot as unknown as Queue | null;
  const subs = useSubscriptions();
  const c = s?.capacity;
  const pressure = s?.pending_pressure;
  const fresh =
    s &&
    s.pending_complete &&
    !s.freshness.stale &&
    !s.freshness.last_error &&
    !d.error;
  return (
    <main className="eq">
      <header className="eq-top">
        <img src="/clusterx-icon.svg" width="36" height="36" alt="" />
        <div>
          <h1>PT 资源看板</h1>
          <small>{s?.queue ?? "Clusterx Monitor"} · v3.1</small>
        </div>
        <div className="eq-tools">
          <span
            title={s ? new Date(s.generated_at).toLocaleString("zh-CN") : ""}
            className={fresh ? "eq-fresh" : "eq-warn"}
          >
            {s
              ? time(s.generated_at) +
                (fresh
                  ? " 更新"
                  : !s.pending_complete
                    ? " 明细待核实"
                    : " 数据延迟")
              : "连接中"}
          </span>
          <button onClick={() => void d.refresh()} disabled={d.refreshing}>
            刷新
          </button>
          <button
            onClick={() => setTheme(theme === "light" ? "dark" : "light")}
          >
            {theme === "light" ? "深色" : "浅色"}
          </button>
          {subs.enabled && (
            <button
              onClick={() => subs.open({ view: subs.email ? "list" : "login" })}
            >
              我的关注
            </button>
          )}
          <button onClick={() => setAdmin(true)}>管理</button>
        </div>
      </header>
      {[
        d.error,
        d.historyError,
        d.statusError,
        d.policyError,
        s?.freshness.last_error,
        d.serviceStatus?.snapshot.last_error,
        s?.policy_config?.error,
      ]
        .filter(Boolean)
        .map((m, i) => (
          <p className="eq-msg" role="alert" key={i}>
            {m}
          </p>
        ))}
      {!s || !c ? (
        <p className="eq-empty">等待队列快照…</p>
      ) : s.schema_version !== 3 ? (
        <p>请连接 v3 弹性队列服务</p>
      ) : (
        <>
          <section className="eq-hero eq-panel">
            <div className="eq-stats">
              <div className="eq-title">
                <h2>队列配额</h2>
                <span>GPU · 弹性队列</span>
              </div>
              <div className="eq-amount">
                <b>{c.allocated_gpu}</b> / {c.total_gpu} 卡已分配{" "}
                <strong>
                  {pct((c.allocated_gpu / Math.max(1, c.total_gpu)) * 100)}
                </strong>
              </div>
              <div className="eq-bar">
                <i
                  style={{
                    width:
                      Math.min(
                        100,
                        (c.allocated_gpu / Math.max(1, c.total_gpu)) * 100,
                      ) + "%",
                  }}
                />
              </div>
              <div className="eq-metrics">
                <div>
                  <small>剩余配额</small>
                  <b>{c.remaining_gpu} 卡</b>
                </div>
                <div>
                  <small>等待分配</small>
                  <b>{s.pending_complete ? c.waiting_gpu : "—"} 卡</b>
                </div>
                <div>
                  <small>计算利用率</small>
                  <b>{pct(s.telemetry.gpu_compute_util_avg_pct)}</b>
                </div>
                <div>
                  <small>遥测覆盖</small>
                  <b>
                    {s.telemetry.reported_gpu_count}/{c.allocated_gpu}
                  </b>
                </div>
              </div>
            </div>
            <div className="eq-history">
              <div className="eq-title">
                <h2>分配趋势</h2>
                <div>
                  {[3600, 21600, 86400].map((n) => (
                    <button
                      key={n}
                      aria-pressed={range === n}
                      onClick={() => setRange(n)}
                    >
                      {n / 3600}h
                    </button>
                  ))}
                </div>
              </div>
              <Trend points={d.history?.points ?? []} total={c.total_gpu} />
            </div>
          </section>
          {!s.pending_complete && (
            <div className="eq-msg">
              本次采集不完整，等待需求和共享建议暂不可用。
            </div>
          )}
          {s.warnings.map((m, i) => (
            <div className="eq-msg" key={i}>
              {m}
            </div>
          ))}
          {s.alerts.length > 0 && (
            <details className="eq-msg" open={s.alerts.length <= 2}>
              <summary style={{ cursor: "pointer" }}>
                用量提醒 · {s.alerts.length} 项
              </summary>
              {s.alerts.map((a, i) => (
                <div className="eq-msg" key={i}>
                  <b>
                    {a.subject_type === "workload"
                      ? s.workloads.find((w) => w.workload_id === a.subject)
                          ?.workload_name
                      : a.subject}
                  </b>
                  　{explain(a.code, a.message)}
                </div>
              ))}
            </details>
          )}
          <Usage snapshot={s} />
          <footer>
            队列剩余额度不保证物理卡可用。空闲时可跨组共享，其他组有至少{" "}
            {pressure?.min_jobs} 个任务等待 {pressure?.min_wait_minutes}{" "}
            分钟且仍缺卡时，提示超额组协调。不会自动停止任务。
          </footer>
        </>
      )}
      {admin && (
        <AdminPanel
          elastic
          close={() => setAdmin(false)}
          onConfigured={() => void d.refresh()}
        />
      )}
    </main>
  );
}
export default function ElasticDashboard() {
  return (
    <SubscriptionsProvider>
      <Dashboard />
    </SubscriptionsProvider>
  );
}
