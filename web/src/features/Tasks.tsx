import { useMemo, useRef, useState, useEffect } from "react";
import {
  useReactTable,
  getCoreRowModel,
  getSortedRowModel,
  type ColumnDef,
  flexRender,
  type SortingState,
} from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Search, ArrowUpDown, ArrowUp, ArrowDown } from "lucide-react";
import {
  type Task,
  type Dashboard,
  type Jump,
  stages,
  duration,
  pct,
  fmt,
} from "../types";
import { FollowActions, useSubscriptions, isFollowed } from "../Subscriptions";
import { priorities, priorityLabel, waitLabel } from "./Scheduling";
import { WaitBadge } from "./Pool";
import { Options } from "./Members";
export function Stage({ stage }: { stage: Task["stage"] }) {
  return <span className={"phase " + stage}>{stages[stage]}</span>;
}
const kinds: Record<string, string> = {
  trainingJob: "训练",
  aid: "开发机",
  air: "推理部署",
  spot: "闲时开发机",
};
export function taskKind(t: Task) {
  return kinds[t.cpu_spot ? "spot" : t.type] ?? t.type;
}
export function matches(t: Task, f: Record<string, string>) {
  return (
    (!f.priority ||
      (priorities.includes(t.priority ?? "") ? t.priority : "unknown") ===
        f.priority) &&
    (!f.fleet || t.queue_key === f.fleet) &&
    (!f.kind ||
      f.kind === "following" ||
      (f.kind === "spot" ? t.cpu_spot : f.kind === t.type)) &&
    (!f.user || f.user === t.user) &&
    (!f.group || f.group === t.group) &&
    (!f.stage ||
      f.stage === t.stage ||
      (f.stage === "blocked" && !!t.policy_wait) ||
      (f.stage === "issues" && t.issues.length > 0) ||
      (f.stage === "limits" && t.limit_violation) ||
      (f.stage === "gpu_queue" &&
        !t.cpu_spot &&
        ["WAITING", "PARTIAL"].includes(t.stage)) ||
      (f.stage === "queue" && ["WAITING", "PARTIAL"].includes(t.stage))) &&
    (!f.q ||
      [
        t.workload_name,
        t.resource_name,
        taskKind(t),
        t.priority,
        priorityLabel(t.priority),
        t.type,
        t.workload_id,
        t.user,
        t.group,
        ...t.nodes,
      ]
        .join(" ")
        .toLowerCase()
        .includes(f.q.trim().toLowerCase()))
  );
}
const cols: ColumnDef<Task>[] = [
  {
    header: "任务 / 成员",
    accessorKey: "workload_name",
    cell: ({ row: { original: t } }) => (
      <>
        <button
          title={[t.workload_name, ...t.issues].join("\n")}
          className="taskname plain"
        >
          {t.resource_violation ? (
            <em className="limit-flag">超限</em>
          ) : (
            t.issues.length > 0 && <em>● </em>
          )}
          {t.workload_name}
        </button>
        <small>
          {t.user}　/　{t.group}　·　
          {taskKind(t)}
          {!t.cpu_spot && (
            <span className="mobile-gpu">
              {" "}
              · {t.total_gpu}/{t.requested_gpu ?? "—"} 卡
            </span>
          )}
        </small>
      </>
    ),
  },
  {
    header: "状态",
    accessorKey: "stage",
    cell: ({ row }) => (
      <>
        <Stage stage={row.original.stage} />
        {row.original.policy_wait ? (
          <small className="policy-badge" title="根据队列策略推断">
            {waitLabel(row.original)} · 推断
          </small>
        ) : (
          <WaitBadge check={row.original.wait_check} />
        )}
      </>
    ),
  },
  {
    header: "分配 / 申请",
    accessorKey: "total_gpu",
    cell: ({ row }) => (
      <>
        {row.original.cpu_spot ? (
          <>
            <b>{fmt(row.original.total_cpu, " 核")}</b>
            <small>{fmt(row.original.total_memory_gib, " GiB")}</small>
          </>
        ) : (
          <>
            <b title="已分配 / 申请 GPU">{row.original.total_gpu}</b> /{" "}
            {row.original.requested_gpu ?? "—"} 卡
          </>
        )}
      </>
    ),
  },
  {
    header: "待分配",
    accessorKey: "waiting_gpu",
    cell: ({ row }) => row.original.waiting_gpu ?? "—",
  },
  {
    header: "运行时长",
    accessorKey: "runtime_hours",
    cell: ({ row }) => fmt(row.original.runtime_hours, " h"),
  },
  {
    header: "排队时长",
    accessorKey: "queue_age_seconds",
    cell: ({ row }) => duration(row.original.queue_age_seconds),
  },
  {
    header: "算力",
    accessorFn: (t) => t.telemetry.gpu_compute_util_avg_pct,
    cell: ({ row }) => pct(row.original.telemetry.gpu_compute_util_avg_pct),
  },
  {
    header: "单卡功耗",
    accessorFn: (t) => t.telemetry.gpu_power_avg_w,
    cell: ({ row }) => fmt(row.original.telemetry.gpu_power_avg_w, " W"),
  },
];
const specCols: ColumnDef<Task>[] = [
  { header: "队列", accessorFn: (t) => (t.cpu_spot ? "CPU 闲时" : "P 弹性") },
  {
    header: "申请 CPU",
    accessorKey: "requested_cpu",
    cell: ({ row }) => fmt(row.original.requested_cpu, " 核"),
  },
  {
    header: "申请内存",
    accessorKey: "requested_memory_gib",
    cell: ({ row }) => fmt(row.original.requested_memory_gib, " GiB"),
  },
];
const replica: ColumnDef<Task> = {
  header: "副本",
  accessorKey: "replicas",
  cell: ({ row: { original: t } }) => (
    <>
      {fmt(t.replicas)}
      <small>
        {t.replicas && t.requested_gpu != null
          ? fmt(t.requested_gpu / t.replicas, " 卡/副本")
          : "—"}
      </small>
    </>
  ),
};
const instances: ColumnDef<Task> = {
  header: "实例",
  accessorKey: "instances",
  cell: ({ row }) => fmt(row.original.instances),
};
const priorityColumn: ColumnDef<Task> = {
  id: "priority",
  header: "优先级",
  accessorFn: (t) => {
    const rank = priorities.indexOf(t.priority ?? "");
    return rank < 0 ? undefined : rank;
  },
  sortDescFirst: true,
  sortUndefined: "last",
  cell: ({ row: { original: t } }) => (
    <span
      className="priority-level"
      data-level={t.priority}
      title={t.priority ?? "未知"}
    >
      {priorityLabel(t.priority)}
    </span>
  ),
};
const controls: ColumnDef<Task> = {
  id: "follow",
  header: () => <span>关注 / 通知</span>,
  enableSorting: false,
  cell: ({ row }) => <FollowActions workload={row.original} compact />,
};
function columns(kind: string | undefined, enabled: boolean) {
  const visible =
    kind === "spot"
      ? [...cols.slice(0, 2), ...specCols.slice(1), cols[4], cols[5]]
      : kind === "aid"
        ? [...cols.slice(0, 3), ...specCols, cols[4], cols[5]]
        : kind === "air"
          ? [
              ...cols.slice(0, 3),
              replica,
              ...specCols.slice(1),
              cols[4],
              cols[6],
            ]
          : kind === "trainingJob"
            ? [...cols.slice(0, 3), instances, ...cols.slice(3)]
            : cols;
  return [
    ...visible.slice(0, 2),
    priorityColumn,
    ...visible.slice(2),
    ...(enabled ? [controls] : []),
  ];
}
export function Tasks({
  d,
  f,
  me,
  jump,
  active,
  stale = false,
}: {
  d: Dashboard;
  f: Record<string, string>;
  me: string;
  jump: Jump;
  active: boolean;
  stale?: boolean;
}) {
  const [sorting, set] = useState<SortingState>([]);
  const own = d.users.find((u) => u.user === me);
  const { user, group, stage, kind, q, fleet, priority } = f;
  const subs = useSubscriptions();
  const visibleColumns = useMemo(
    () => columns(kind, Boolean(subs?.enabled)),
    [kind, subs?.enabled],
  );
  const following = subs?.following;
  const follows = (t: Task) => !!following && isFollowed(following, t);
  const facets = [
    ["", "全部任务"],
    ["trainingJob", "训练任务"],
    ["air", "推理部署"],
    ["aid", "开发机"],
    ["spot", "闲时开发机"],
    ...(subs?.enabled ? [["following", "我的关注"]] : []),
  ];
  const data = useMemo(
    () =>
      (stale
        ? d.tasks.map((t) => (t.policy_wait ? { ...t, policy_wait: null } : t))
        : d.tasks
      )
        .filter(
          (t) =>
            matches(t, { user, group, stage, kind, q, fleet, priority }) &&
            (kind !== "following" || follows(t)),
        )
        .sort(
          (a, b) =>
            (b.waiting_gpu ?? 0) - (a.waiting_gpu ?? 0) ||
            b.total_gpu - a.total_gpu,
        ),
    [d, user, group, stage, kind, q, fleet, priority, following, stale],
  );
  const table = useReactTable({
    data,
    columns: visibleColumns,
    state: { sorting },
    onSortingChange: set,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getRowId: (t) => t.workload_id,
  });
  const rows = table.getRowModel().rows;
  const scroll = useRef<HTMLDivElement>(null);
  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroll.current,
    initialRect: { width: 1200, height: 650 },
    estimateSize: () => 61,
    overscan: 6,
    enabled: rows.length > 80,
  });
  const items = virtual.getVirtualItems();
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = 0;
  }, [user, group, stage, kind, q, fleet, priority, sorting]);
  const update = (x: Record<string, string>) => jump({ ...f, ...x }, true);
  const limits = items.length
    ? [items[0].index, items.at(-1)!.index + 1]
    : [0, rows.length > 80 ? 22 : rows.length];
  return (
    <section className="panel tasks">
      <div className="kind-tabs" aria-label="任务类型">
        {facets.map(([k, label]) => (
          <button
            key={k}
            aria-pressed={(kind ?? "") === k}
            onClick={() => {
              set([]);
              jump({ view: "tasks", kind: k });
            }}
          >
            {label}
            <b>
              {
                d.tasks.filter((t) =>
                  k === "following" ? follows(t) : matches(t, { kind: k }),
                ).length
              }
            </b>
          </button>
        ))}
      </div>
      <div className="tools">
        <h2>
          任务列表{" "}
          <small>
            {rows.length} 项 ·{" "}
            {kind === "spot"
              ? "CPU 闲时队列"
              : data.reduce((n, t) => n + t.total_gpu, 0) + " 卡"}
          </small>
        </h2>
        <div className="seg">
          {[
            ["全部", {}],
            ["我的任务", { user: me }],
            ["本组任务", { group: own?.group ?? "" }],
            ["排队中", { stage: "queue" }],
            ["异常", { stage: "issues" }],
          ].map(([text, params], i) => (
            <button
              key={String(text)}
              disabled={(i === 1 || i === 2) && !own}
              aria-pressed={
                !![
                  !user && !group && !stage && !fleet && !priority && !q,
                  user && me === user,
                  group && own?.group === group,
                  stage === "queue",
                  stage === "issues",
                ][i]
              }
              onClick={() =>
                jump({
                  view: f.view ?? "",
                  kind,
                  ...(i && priority ? { priority } : {}),
                  ...(params as Record<string, string>),
                })
              }
            >
              {String(text)}
            </button>
          ))}
        </div>
      </div>
      <div className="tools filters">
        <label className="search">
          <Search size={16} />
          <input
            type="search"
            placeholder="搜索任务、账号、节点或 Pod"
            aria-label="搜索任务"
            value={q ?? ""}
            onChange={(e) => update({ q: e.target.value })}
          />
        </label>
        <select
          aria-label="筛选队列"
          value={fleet ?? ""}
          onChange={(e) =>
            update({ fleet: e.target.value, kind: "", stage: "" })
          }
        >
          <option value="">全部队列</option>
          <option value="elastic">P 弹性队列</option>
          <option value="spot">CPU 闲时队列</option>
        </select>
        <select
          aria-label="按组筛选"
          value={group ?? ""}
          onChange={(e) => update({ group: e.target.value, user: "" })}
        >
          <option value="">全部分组</option>
          {d.groups.map((g) => (
            <option key={g.group}>{g.group}</option>
          ))}
        </select>
        <select
          aria-label="按账号筛选"
          value={user ?? ""}
          onChange={(e) => update({ user: e.target.value, group: "" })}
        >
          <option value="">全部账号</option>
          <Options d={d} active={active && !user} />
        </select>
        <select
          aria-label="按优先级筛选"
          value={priority ?? ""}
          onChange={(e) => update({ priority: e.target.value })}
        >
          <option value="">全部优先级</option>
          {priorities
            .slice()
            .reverse()
            .map((value) => (
              <option key={value} value={value}>
                {priorityLabel(value)} · {value}
              </option>
            ))}
          <option value="unknown">未知优先级</option>
        </select>
        <select
          aria-label="按状态筛选"
          value={stage ?? ""}
          onChange={(e) => update({ stage: e.target.value })}
        >
          <option value="">全部状态</option>
          {Object.entries(stages).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
          <option value="queue">全部排队</option>
          <option value="blocked">受排队策略限制</option>
          <option value="gpu_queue">P 队列排队</option>
          <option value="limits">资源或时长超限</option>
          <option value="issues">异常</option>
        </select>
        {(q || user || group || stage || kind || fleet || priority) && (
          <button
            className="plain"
            onClick={() => jump({ view: f.view ?? "" })}
          >
            清除筛选
          </button>
        )}
      </div>
      {stale && stage === "blocked" && (
        <p className="notice">快照已过期，暂停判断阻塞。</p>
      )}
      <div className="scroll" ref={scroll}>
        <table>
          <thead>
            <tr>
              {table.getHeaderGroups()[0].headers.map((h) => {
                const order = h.column.getIsSorted(),
                  Icon =
                    order === "asc"
                      ? ArrowUp
                      : order === "desc"
                        ? ArrowDown
                        : ArrowUpDown;
                return (
                  <th
                    key={h.id}
                    aria-sort={
                      order === "asc"
                        ? "ascending"
                        : order === "desc"
                          ? "descending"
                          : "none"
                    }
                  >
                    {!h.column.getCanSort() ? (
                      flexRender(h.column.columnDef.header, h.getContext())
                    ) : (
                      <button
                        className="plain"
                        onClick={h.column.getToggleSortingHandler()}
                      >
                        {flexRender(h.column.columnDef.header, h.getContext())}
                        <Icon size={12} />
                      </button>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {limits[0] > 0 && <tr style={{ height: limits[0] * 61 }} />}
            {rows.slice(...limits).map((row) => (
              <tr key={row.id} onClick={() => jump({ ...f, task: row.id })}>
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id}>
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))}
            {limits[1] < rows.length && (
              <tr style={{ height: (rows.length - limits[1]) * 61 }} />
            )}
          </tbody>
        </table>
      </div>
      {!rows.length &&
        !(stale && stage === "blocked") &&
        (kind === "following" && subs?.enabled && !subs.email ? (
          <p className="empty">
            <button onClick={() => subs.open({ view: "login" })}>
              验证邮箱查看关注
            </button>
          </p>
        ) : (
          <p className="empty">当前范围没有任务</p>
        ))}
    </section>
  );
}
