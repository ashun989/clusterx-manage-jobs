// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { Usage, type Queue } from "./ElasticDashboard";

vi.mock("./Subscriptions", () => ({
  useSubscriptions: () => ({ enabled: false }),
}));
const data = {
  queue: "q",
  pending_complete: true,
  capacity: { total_gpu: 384 },
  groups: [
    {
      group: "alpha",
      allocated_gpu: 16,
      gpu_quota: 8,
      extra_gpu: 8,
      members: ["alice"],
      waiting_gpu: 0,
      status: "coordinate",
    },
    {
      group: "beta",
      allocated_gpu: 0,
      gpu_quota: 16,
      members: ["bob", "carol"],
      waiting_gpu: 8,
      status: "compliant",
    },
  ],
  users: [
    {
      user: "alice",
      group: "alpha",
      allocated_gpu: 16,
      waiting_gpu: 0,
      workload_count: 1,
    },
    {
      user: "bob",
      group: "beta",
      allocated_gpu: 0,
      waiting_gpu: 8,
      workload_count: 1,
    },
    {
      user: "carol",
      group: "beta",
      allocated_gpu: 0,
      waiting_gpu: 0,
      workload_count: 0,
    },
  ],
  workloads: [
    {
      workload_id: "one",
      workload_name: "Atlas",
      user: "alice",
      group: "alpha",
      stage: "STARTING",
      status: "PENDING",
      type: "trainingJob",
      requested_gpu: 16,
      total_gpu: 16,
      waiting_gpu: 0,
      placements: [],
      telemetry: {},
    },
  ],
  pending_workloads: [
    {
      workload_id: "two",
      workload_name: "Birch",
      user: "bob",
      group: "beta",
      stage: "WAITING",
      status: "PENDING",
      type: "trainingJob",
      requested_gpu: 8,
      total_gpu: 0,
      waiting_gpu: 8,
      placements: [],
      telemetry: {},
    },
  ],
} as unknown as Queue;
beforeEach(() => {
  vi.stubGlobal("localStorage", { getItem: () => null, setItem: vi.fn() });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("shows my allocation, group sharing and restores all tasks", () => {
  render(<Usage snapshot={data} />);
  fireEvent.change(screen.getByLabelText("选择我的账号"), {
    target: { value: "alice" },
  });
  expect(screen.queryByText("Birch")).toBeNull();
  expect(screen.getByText("共享使用 8 卡")).toBeVisible();
  expect(localStorage.setItem).toHaveBeenCalledWith(
    "pt-monitor:user:q",
    "alice",
  );
  fireEvent.click(screen.getByText("查看全部"));
  expect(screen.getByText("Birch")).toBeVisible();
});
it("filters by group and separates starting from waiting", () => {
  render(<Usage snapshot={data} />);
  fireEvent.click(screen.getByText("beta"));
  expect(screen.queryByText("Atlas")).toBeNull();
  fireEvent.click(screen.getByText("清除筛选"));
  fireEvent.change(screen.getByLabelText("按状态筛选"), {
    target: { value: "STARTING" },
  });
  expect(screen.getByText("Atlas")).toBeVisible();
  expect(screen.queryByText("Birch")).toBeNull();
});

it("does not present an unverified group surplus as a confirmed allocation", () => {
  render(<Usage snapshot={{ ...data, pending_complete: false }} />);
  fireEvent.change(screen.getByLabelText("选择我的账号"), {
    target: { value: "alice" },
  });
  expect(screen.getByText("明细待核实")).toBeVisible();
  expect(screen.queryByText("共享使用 8 卡")).toBeNull();
  fireEvent.change(screen.getByLabelText("选择我的账号"), {
    target: { value: "carol" },
  });
  expect(screen.getByText(/按已归属任务估算余量 16 卡/)).toBeVisible();
  expect(screen.queryByText("组内目标余量 16 卡")).toBeNull();
});

it("shows idle members by default and drills down to their group's tasks", () => {
  const snapshot = {
    ...data,
    groups: data.groups.map((g) =>
      g.group === "alpha"
        ? { ...g, gpu_quota: 24, extra_gpu: 0, members: ["alice", "carol"] }
        : { ...g, members: ["bob"] },
    ),
    users: data.users.map((u) =>
      u.user === "carol" ? { ...u, group: "alpha" } : u,
    ),
  };
  render(<Usage snapshot={snapshot} />);
  const select = screen.getByLabelText("选择我的账号");
  expect(screen.getByLabelText("成员范围")).toHaveValue("all");
  for (const input of [select, screen.getByLabelText("按账号筛选")]) {
    expect(
      input.querySelector('optgroup[label="alpha"] option[value="carol"]'),
    ).toBeTruthy();
  }
  fireEvent.change(select, { target: { value: "carol" } });
  expect(screen.getByText("0 个任务 · 待分配 0 卡")).toBeVisible();
  expect(screen.getByText("alpha · 组内用量 16 / 24 卡")).toBeVisible();
  expect(screen.getByText("组内目标余量 8 卡")).toBeVisible();
  expect(screen.getByText("当前范围没有任务")).toBeVisible();
  fireEvent.click(screen.getByText("查看本组"));
  expect(screen.getByText("Atlas")).toBeVisible();
  expect(screen.queryByText("Birch")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /carol.*暂无任务/ }));
  expect(screen.queryByText("Atlas")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /alice.*16 卡/ }));
  expect(screen.getByText("Atlas")).toBeVisible();
});
it("includes waiting users in active mode and clears a hidden task filter", () => {
  render(<Usage snapshot={data} />);
  const range = screen.getByLabelText("成员范围");
  fireEvent.change(screen.getByLabelText("选择我的账号"), {
    target: { value: "carol" },
  });
  fireEvent.change(range, { target: { value: "active" } });
  expect(screen.getByLabelText("按账号筛选")).toHaveValue("");
  expect(screen.queryAllByRole("option", { name: "carol" })).toHaveLength(0);
  expect(screen.getAllByRole("option", { name: "bob" })).toHaveLength(2);
  expect(screen.getByText("Birch")).toBeVisible();
  fireEvent.click(screen.getByText("查看本组"));
  expect(screen.queryByText("暂无任务")).toBeNull();
  fireEvent.change(range, { target: { value: "all" } });
  expect(screen.getByText("暂无任务")).toBeVisible();
  expect(screen.getByLabelText("选择我的账号")).toHaveValue("carol");
});
it("preserves group usage when a saved member finishes the last task", () => {
  vi.stubGlobal("localStorage", { getItem: () => "bob" });
  const { rerender } = render(<Usage snapshot={data} />);
  rerender(
    <Usage
      snapshot={{
        ...data,
        pending_workloads: [],
        groups: data.groups.map((g) => ({ ...g, waiting_gpu: 0 })),
        users: data.users.map((u) =>
          u.user === "bob" ? { ...u, workload_count: 0, waiting_gpu: 0 } : u,
        ),
      }}
    />,
  );
  expect(screen.getByText("0 个任务 · 待分配 0 卡")).toBeVisible();
  expect(screen.getByText("组内目标余量 16 卡")).toBeVisible();
});

it("shows releasing workers independently of pending tasks", () => {
  render(
    <Usage
      snapshot={{
        ...data,
        workloads: data.workloads.map((t) => ({
          ...t,
          stage: "TERMINATING",
          status: "TERMINATING",
        })),
      }}
    />,
  );
  fireEvent.change(screen.getByLabelText("按状态筛选"), {
    target: { value: "TERMINATING" },
  });
  expect(screen.getByText("Atlas")).toBeVisible();
  expect(screen.queryByText("Birch")).toBeNull();
  expect(screen.getByText("1 项 · 已分配 16 卡")).toBeVisible();
});
