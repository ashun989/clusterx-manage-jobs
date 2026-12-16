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
      members: ["bob"],
      waiting_gpu: 8,
      status: "compliant",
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
  fireEvent.change(screen.getByLabelText("选择我的账号"), { target: { value: "alice" } });
  expect(screen.getByText("明细待核实")).toBeVisible();
  expect(screen.queryByText("共享使用 8 卡")).toBeNull();
});
