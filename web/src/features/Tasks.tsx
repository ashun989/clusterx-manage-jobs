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
import { WaitBadge } from "./Pool";
import { Options } from "./Members";
export function Stage({ stage }: { stage: Task["stage"] }) {
  return <span className={"phase " + stage}>{stages[stage]}</span>;
}
export function matches(t: Task, f: Record<string, string>) {
  return (
    (!f.user || f.user === t.user) &&
    (!f.group || f.group === t.group) &&
    (!f.stage ||
      f.stage === t.stage ||
      (f.stage === "issues" && t.issues.length > 0) ||
      (f.stage === "queue" && ["WAITING", "PARTIAL"].includes(t.stage))) &&
    (!f.q ||
      [
        t.workload_name,
        t.resource_name,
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
          {t.type === "aid" ? "开发机" : t.type === "air" ? "部署" : "训练"}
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
        <WaitBadge check={row.original.wait_check} />
      </>
    ),
  },
  {
    header: "分配 / 申请",
    accessorKey: "total_gpu",
    cell: ({ row }) => (
      <>
        <b>{row.original.total_gpu}</b> / {row.original.requested_gpu ?? "—"}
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
export function Tasks({
  d,
  f,
  me,
  jump,
  active,
}: {
  d: Dashboard;
  f: Record<string, string>;
  me: string;
  jump: Jump;
  active: boolean;
}) {
  const [sorting, set] = useState<SortingState>([]);
  const own = d.users.find((u) => u.user === me);
  const { user, group, stage, q } = f;
  const data = useMemo(
    () =>
      d.tasks
        .filter((t) => matches(t, { user, group, stage, q }))
        .sort(
          (a, b) =>
            (b.waiting_gpu ?? 0) - (a.waiting_gpu ?? 0) ||
            b.total_gpu - a.total_gpu,
        ),
    [d, user, group, stage, q],
  );
  const table = useReactTable({
    data,
    columns: cols,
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
  }, [user, group, stage, q, sorting]);
  const update = (x: Record<string, string>) => jump({ ...f, ...x }, true);
  const limits = items.length
    ? [items[0].index, items.at(-1)!.index + 1]
    : [0, rows.length > 80 ? 22 : rows.length];
  return (
    <section className="panel tasks">
      <div className="tools">
        <h2>
          任务列表{" "}
          <small>
            {rows.length} 项 · {data.reduce((n, t) => n + t.total_gpu, 0)} 卡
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
                  !user && !group && !stage,
                  user && me === user,
                  group && own?.group === group,
                  stage === "queue",
                  stage === "issues",
                ][i]
              }
              onClick={() =>
                jump({
                  view: f.view ?? "",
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
          <option value="issues">异常</option>
        </select>
        {(q || user || group || stage) && (
          <button
            className="plain"
            onClick={() => jump({ view: f.view ?? "" })}
          >
            清除筛选
          </button>
        )}
      </div>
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
                    <button
                      className="plain"
                      onClick={h.column.getToggleSortingHandler()}
                    >
                      {flexRender(h.column.columnDef.header, h.getContext())}
                      <Icon size={12} />
                    </button>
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
      {!rows.length && <p className="empty">当前范围没有任务</p>}
    </section>
  );
}
