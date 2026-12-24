// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Account, Members } from "./features/Members";
import { Tasks, matches } from "./features/Tasks";
import { csv, HistoryCoverage } from "./features/History";
import { mock } from "./mock";
import { type Dashboard, type Report } from "./types";
import { useState } from "react";
import { version } from "../package.json";
import { Metrics } from "./features/Overview";
import { Scheduling } from "./features/Scheduling";
import { Supply } from "./features/Supply";
import { WaitPanel } from "./features/Pool";
import { Attention } from "./features/Attention";
import { ReleaseNotes, DeveloperContact } from "./features/BoardInfo";
const d = mock("/dashboard") as Dashboard;
const me = "researcher-16";
function Wrapper({ source = d }: { source?: Dashboard }) {
  const [user, choose] = useState(me),
    [active, onActive] = useState(false),
    [f, jump] = useState<Record<string, string>>({});
  const props = { d: source, me: user, active, onActive, jump };
  return f.view === "members" ? (
    <Members {...props} group={f.group} />
  ) : (
    <>
      <Account {...props} choose={choose} />
      <Tasks {...props} f={f} />
    </>
  );
}
afterEach(() => cleanup());
it("lists every configured account by default and shows idle headroom", () => {
  render(<Wrapper />);
  expect(screen.getByLabelText("成员范围")).toHaveValue("all");
  expect(
    within(screen.getByLabelText("选择我的账号")).getAllByRole("option"),
  ).toHaveLength(21);
  expect(screen.getByText("0 卡")).toBeVisible();
  expect(screen.getByText("48 / 80 卡")).toBeVisible();
  expect(screen.getByText("32 卡")).toBeVisible();
  fireEvent.click(screen.getByText("查看本组"));
  expect(screen.getByText("暂无任务")).toBeVisible();
  expect(screen.getAllByText("历史用量 →")).toHaveLength(4);
  fireEvent.change(screen.getByLabelText("成员范围"), {
    target: { value: "active" },
  });
  expect(screen.getAllByText("历史用量 →")).toHaveLength(3);
});
it("includes waiting members and preserves the selected account", () => {
  render(<Wrapper />);
  fireEvent.change(screen.getByLabelText("成员范围"), {
    target: { value: "active" },
  });
  expect(
    within(screen.getByLabelText("选择我的账号")).getAllByRole("option"),
  ).toHaveLength(16);
  fireEvent.change(screen.getByLabelText("成员范围"), {
    target: { value: "all" },
  });
  expect(screen.getByLabelText("选择我的账号")).toHaveValue(me);
});
it("labels incomplete data as provisional", () => {
  render(<Wrapper source={{ ...d, pending_complete: false }} />);
  expect(screen.getByText(/估算余量/)).toBeVisible();
  expect(screen.queryByText("组内目标余量")).toBeNull();
});
it("handles burst and zero quota", () => {
  render(
    <Wrapper
      source={{ ...d, groups: d.groups.map((g) => ({ ...g, gpu_quota: 0 })) }}
    />,
  );
  expect(screen.getByText("共享 48 卡")).toBeVisible();
});
it("can drill down from an idle account then clear the filter", () => {
  render(<Wrapper />);
  fireEvent.click(screen.getByText(/个人用量/));
  expect(screen.getByText("当前范围没有任务")).toBeVisible();
  fireEvent.click(screen.getByText("清除筛选"));
  expect(screen.getAllByText(/vision-stage-/)).toHaveLength(20);
});
it("filters on pending, releasing, owner, node, task and stage", () => {
  const t = { ...d.tasks[0], stage: "TERMINATING" as const };
  expect(matches(t, { stage: "TERMINATING", q: "NODE-1", user: t.user })).toBe(
    true,
  );
  expect(matches(t, { stage: "queue" })).toBe(false);
  expect(matches(d.tasks.at(-1)!, { stage: "queue" })).toBe(true);
  render(<Wrapper />);
  fireEvent.click(screen.getByRole("button", { name: "排队中" }));
  expect(screen.getAllByText(/vision-stage-/)).toHaveLength(5);
  fireEvent.change(screen.getByLabelText("搜索任务"), {
    target: { value: "stage-18" },
  });
  expect(screen.getAllByText(/vision-stage-/)).toHaveLength(1);
});
it("supports sorting and filtering 500 tasks without mounting the full table", () => {
  const tasks = Array.from({ length: 500 }, (_, i) => ({
    ...d.tasks[i % 20],
    workload_id: "v" + i,
    workload_name: "sim-" + i,
  }));
  const start = performance.now();
  for (let i = 0; i < 20; i++) tasks.filter((t) => matches(t, { q: "sim-49" }));
  console.log("500 task filter avg ms", (performance.now() - start) / 20);
  render(<Wrapper source={{ ...d, tasks }} />);
  expect(screen.getAllByText(/sim-/).length).toBeLessThan(80);
  fireEvent.click(screen.getByText("分配 / 申请"));
  expect(screen.getByText("分配 / 申请").closest("th")).toHaveAttribute(
    "aria-sort",
    "descending",
  );
});
it("quotes CSV fields and neutralizes formula prefixes", () => {
  const r = mock("/analytics") as Report;
  r.users[0].name = '=x,"a"';
  expect(csv(r)).toContain(`"'=x,""a"""`);
});

it("shows highlights before opening the release notes", () => {
  render(<ReleaseNotes />);
  const line = screen.getByText(__RECENT_RELEASES__[0].summary);
  expect(line).toBeVisible();
  expect(line.closest("summary")).toHaveTextContent("v" + version + " 更新");
  const notes = line.closest("details")!;
  expect(notes.open).toBe(false);
  fireEvent.click(line);
  expect(notes.open).toBe(true);
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getByRole("link", { name: "完整更新记录" })).toHaveAttribute(
    "href",
    "https://github.com/ashun989/clusterx-manage-jobs/blob/main/web/CHANGELOG.md",
  );
});
it("uses deployment contacts and omits missing or invalid links", () => {
  const { rerender } = render(<DeveloperContact />);
  expect(screen.getByRole("link", { name: "GitHub 开源仓库" })).toHaveAttribute(
    "href",
    "https://github.com/ashun989/clusterx-manage-jobs",
  );
  const developer = {
    name: "示例",
    email: "dev@example.org",
    feishuOpenId: "ou_example",
  };
  vi.stubGlobal("__CLUSTERX_MONITOR_CONFIG__", { developer });
  try {
    rerender(<DeveloperContact />);
    expect(screen.getByRole("link", { name: /飞书.*示例/ })).toHaveAttribute(
      "href",
      "https://applink.feishu.cn/client/chat/open?openId=ou_example",
    );
    expect(
      screen.getByRole("link", { name: "dev@example.org" }),
    ).toHaveAttribute("href", "mailto:dev@example.org");
    developer.feishuOpenId = "bad&redirect=other";
    developer.email = "dev@example.org?cc=other";
    rerender(<DeveloperContact />);
    expect(screen.getAllByRole("link")).toHaveLength(1);
    expect(screen.getByText(/飞书.*示例/)).toBeVisible();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("distinguishes available history from the selected window in Beijing time", () => {
  const r = mock("/analytics") as Report;
  r.queue_since = Date.parse("2026-01-05T04:32:28Z") / 1000;
  r.breakdown_since = r.queue_since + 3600;
  r.first = r.queue_since + 7200;
  render(
    <HistoryCoverage r={r} start={r.queue_since - 60} end={r.first + 60} />,
  );
  const control = screen.getByText("时间详情");
  expect(control.closest("details")!.open).toBe(false);
  expect(screen.getByText(/14:32$/)).toBeVisible();
  fireEvent.click(control);
  for (const time of ["12:32:28", "13:32:28", "14:32:28"]) {
    expect(screen.getByText(new RegExp(time))).toBeVisible();
    expect(csv(r)).toContain(time);
  }
  expect(screen.getByText(/较早的时段未计入用量/)).toBeVisible();
});
it("marks over-limit tasks and includes them in the issues filter", () => {
  const task = {
    ...d.tasks[0],
    resource_violation: true,
    issues: ["每节点申请 25 GiB 内存，上限 24 GiB"],
  };
  render(<Wrapper source={{ ...d, tasks: [task, ...d.tasks.slice(1)] }} />);
  fireEvent.click(screen.getByRole("button", { name: "异常" }));
  expect(screen.getByText("超限").closest("button")?.title).toContain(
    "上限 24 GiB",
  );
});

it("keeps missing coverage distinct from a fully sampled hour", () => {
  const r = mock("/analytics") as Report;
  const { rerender } = render(<HistoryCoverage r={r} start={1} end={3601} />);
  expect(screen.getByText(/100%/)).toBeVisible();
  rerender(
    <HistoryCoverage
      r={{ ...r, first: null, covered_seconds: 0 }}
      start={1}
      end={3601}
    />,
  );
  expect(screen.getByText(/所选区间暂无记录/)).toBeVisible();
  expect(screen.getByText(/0%/)).toBeVisible();
});
it("groups alerts, handles page changes and navigates to the right subject", () => {
  const jump = vi.fn();
  const group = {
    subject: "test",
    subject_type: "group",
    code: "sharing.coordinate",
    message: "等待协调",
    severity: "warning",
  };
  const alerts = [
    group,
    ...d.alerts,
    d.alerts[0],
    { ...d.alerts[2], subject: "task3" },
  ];
  const { rerender } = render(<Attention d={{ ...d, alerts }} jump={jump} />);
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  const row = screen.getByRole("button", { name: /资源超限/ });
  expect(row).toHaveTextContent(/240 CPU.*2048 GiB/);
  expect(row.textContent?.match(/240 CPU/g)).toHaveLength(1);
  fireEvent.click(row);
  expect(jump).toHaveBeenCalledWith({ task: "task0" });
  fireEvent.click(screen.getByRole("button", { name: "下一页提醒" }));
  fireEvent.click(screen.getByRole("button", { name: /等待协调/ }));
  expect(jump).toHaveBeenCalledWith({ view: "members", group: "test" });
  rerender(<Attention d={d} jump={jump} />);
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: /需要关注/ }));
  expect(screen.queryByRole("listitem")).toBeNull();
  rerender(<Attention d={{ ...d, alerts: [] }} jump={jump} />);
  expect(screen.queryByText(/需要关注/)).toBeNull();
});

it("keeps shared GPU availability separate from queue quota and distinguishes missing from zero", () => {
  const { rerender } = render(<Metrics d={d} jump={() => {}} />);
  const toggle = screen.getByRole("button", { name: /共享池未分配/ });
  expect(toggle).toHaveTextContent("6 / 2,000 卡");
  fireEvent.click(toggle);
  expect(screen.getByText(/平台可分给队列/)).toHaveTextContent(
    "2,200 卡（按 1.1 倍超配），还可划拨 100 卡",
  );
  expect(screen.getByText(/汇总数据无法判断/)).toBeVisible();
  rerender(
    <Metrics
      d={{ ...d, capacity: { ...d.capacity, pool: null } }}
      jump={() => {}}
    />,
  );
  expect(toggle).toHaveTextContent("暂不可用");
  rerender(
    <Metrics
      d={{
        ...d,
        capacity: {
          ...d.capacity,
          pool: {
            ...d.capacity.pool!,
            remaining_gpu: 0,
            unallocated_gpu: 0,
            allocated_gpu: 2000,
          },
        },
      }}
      jump={() => {}}
    />,
  );
  expect(toggle).toHaveTextContent("0 / 2,000 卡");
});
it("distinguishes a pool shortfall from a policy finding in the list and drawer", () => {
  const task = d.tasks.at(-1)!;
  expect(matches(task, { stage: "issues" })).toBe(false);
  const { rerender } = render(<Wrapper />);
  expect(screen.getAllByText("共享池不足")).toHaveLength(5);
  rerender(<WaitPanel check={task.wait_check} />);
  expect(screen.getByRole("row", { name: /共享池 GPU/ })).toHaveTextContent(
    "共享池 GPU（卡）862",
  );
  expect(screen.getByText(/不能据此认定外组超额/)).toBeVisible();
  rerender(
    <WaitPanel
      check={{
        state: "fragmented",
        comparisons: [
          { resource: "whole_nodes", needed: 2, remaining: 1, shortfall: 1 },
        ],
      }}
    />,
  );
  expect(screen.getByText(/全卡空闲的节点数少于/)).toBeVisible();
  expect(screen.getByRole("row", { name: /全卡空闲/ })).toHaveTextContent(
    "全卡空闲（台）211",
  );
  rerender(<WaitPanel check={{ state: "unknown", comparisons: [] }} />);
  expect(screen.getByText(/暂不推断排队原因/)).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it("shows per-node tiers from the policy and multiplies only the totals", () => {
  render(<Metrics d={d} jump={() => {}} />);
  const toggle = screen.getByRole("button", { name: "训练规格" });
  fireEvent.click(toggle);
  const spec = within(screen.getByRole("region", { name: "GPU 训练规格" }));
  expect(spec.getByText("example.gpu")).toBeVisible();
  fireEvent.click(spec.getByRole("button", { name: /4 卡.*56 核.*480 GiB/ }));
  const nodes = spec.getByLabelText("节点数");
  fireEvent.change(nodes, { target: { value: "3" } });
  expect(spec.getByText("共 12 卡 · 168 核 · 1440 GiB")).toBeVisible();
  expect(spec.getByText("--num-nodes 3 --gpus-per-task 4")).toBeVisible();
  fireEvent.change(nodes, { target: { value: "0" } });
  expect(nodes).toHaveAttribute("aria-invalid", "true");
  expect(spec.queryByText(/--num-nodes/)).toBeNull();
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "false");
});

it("links current supply to the planner and clearly marks stale samples", () => {
  const jump = vi.fn();
  const { rerender } = render(<Supply d={d} jump={jump} stale={false} />);
  fireEvent.click(screen.getByRole("button", { name: "规划训练" }));
  expect(jump).toHaveBeenCalledWith({ view: "plan" });
  expect(screen.getByText("标准训练余量")).toBeInTheDocument();
  rerender(<Supply d={d} jump={jump} stale />);
  expect(screen.getByText("等待可靠采样")).toBeInTheDocument();
});

it("counts a queue event once, expands both sides, and hides stale events", () => {
  const jump = vi.fn();
  const event = {
    code: "sharing.coordinate",
    subject_type: "queue",
    subject: "sharing.coordinate",
    severity: "warning",
    message: "1 个组配额内等待 8 卡 · 2 个组正在共享 24 卡",
    sharing: {
      demand: [
        { group: "team-1", waiting_gpu: 8, longest_seconds: 2100, reasons: [] },
      ],
      excess_groups: ["team-3", "team-2"],
    },
  };
  const data = {
    ...d,
    groups: d.groups.map((g, i) => ({ ...g, extra_gpu: i * 8 })),
    alerts: [event],
  };
  const { rerender } = render(<Attention d={data} jump={jump} />);
  expect(screen.getByText("需要关注")).toHaveTextContent("需要关注 1");
  const toggle = screen.getByRole("button", { name: /分组协调/ });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(screen.getByText("35 分")).toBeVisible();
  const list = within(
    screen.getByRole("table", { name: "超额使用" }),
  ).getAllByRole("button");
  expect(list.map((b) => b.textContent)).toEqual(["team-3", "team-2"]);
  fireEvent.click(list[0]);
  expect(jump).toHaveBeenCalledWith({ view: "members", group: "team-3" });
  fireEvent.click(toggle);
  expect(screen.queryByRole("table")).toBeNull();
  rerender(<Attention d={data} jump={jump} stale />);
  expect(screen.queryByText("分组协调")).toBeNull();
  const blocked = {
    ...event,
    subject: "sharing.bottleneck",
    code: "sharing.bottleneck",
    message: "节点碎片",
    sharing: { ...event.sharing, excess_groups: [] },
  };
  rerender(<Attention d={{ ...data, alerts: [blocked] }} jump={jump} />);
  fireEvent.click(screen.getByRole("button", { name: /资源瓶颈/ }));
  expect(screen.getByText("节点碎片")).toBeVisible();
  expect(screen.queryByText("超额使用")).toBeNull();
});

it("sorts priorities by rank and combines filters", () => {
  const tasks = ["HIGH", "NORMAL", "HIGHEST", null].map((priority, i) => ({
    ...d.tasks[15 + i],
    priority,
  }));
  const { container } = render(<Wrapper source={{ ...d, tasks }} />);
  const levels = () =>
    Array.from(
      container.querySelectorAll(".priority-level"),
      (e) => e.textContent,
    );
  const sort = screen.getByRole("button", { name: "优先级" });
  fireEvent.click(sort);
  expect(levels()).toEqual(["最高", "高", "普通", "未知"]);
  fireEvent.click(sort);
  expect(levels()).toEqual(["普通", "高", "最高", "未知"]);
  fireEvent.change(screen.getByLabelText("按优先级筛选"), {
    target: { value: "HIGH" },
  });
  fireEvent.change(screen.getByLabelText("按状态筛选"), {
    target: { value: "queue" },
  });
  expect(levels()).toEqual(["高"]);
  fireEvent.click(screen.getByText("清除筛选"));
  expect(levels()).toHaveLength(4);
});

it("explains a policy wait with a linked leader and suppresses stale inferences", () => {
  const jump = vi.fn();
  const leader = { ...d.tasks[15], priority: "HIGHEST" };
  const task = {
    ...d.tasks[16],
    priority: "NORMAL",
    policy_wait: {
      strategy: "BALANCED",
      reason: "higher_priority",
      blocker_id: leader.workload_id,
      source: "inferred",
    } as const,
  };
  const board: Dashboard = {
    ...d,
    tasks: [leader, task],
    scheduling: {
      strategy: "BALANCED",
      status: "available",
      blocker_ids: [leader.workload_id],
      blocked_tasks: 1,
      blocked_gpu: 8,
    },
  };
  const { rerender } = render(
    <Scheduling d={board} stale={false} jump={jump} />,
  );
  expect(screen.getByText(/均衡策略/)).toBeVisible();
  expect(screen.getByText(/共享池差 2 卡/)).toBeVisible();
  fireEvent.click(screen.getByText(/查看受影响的 1 项任务/));
  expect(jump).toHaveBeenCalledWith({
    view: "tasks",
    stage: "blocked",
    fleet: "elastic",
  });
  expect(matches(task, { stage: "blocked" })).toBe(true);
  expect(matches(leader, { stage: "blocked" })).toBe(false);
  rerender(<Scheduling d={board} stale={false} task={task} jump={jump} />);
  fireEvent.click(screen.getByText(leader.workload_name));
  expect(jump).toHaveBeenCalledWith({ task: leader.workload_id });
  rerender(<Scheduling d={board} stale jump={jump} />);
  expect(screen.queryByText(leader.workload_name)).toBeNull();
  expect(screen.getByText(/快照已过期/)).toBeVisible();
});
