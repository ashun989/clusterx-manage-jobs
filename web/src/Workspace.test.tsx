// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mock } from "./mock";
import { type Dashboard } from "./types";
import { matches, SpotSummary } from "./features/Tasks";
import { SubscriptionsProvider, FollowActions } from "./Subscriptions";
import { api } from "./api";
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  api: vi.fn(),
}));
const d = mock("/dashboard") as Dashboard;
const dev = {
  ...d.tasks[1],
  cpu_spot: true,
  type: "aid",
  total_gpu: 0,
  requested_gpu: 0,
  total_cpu: 8,
  total_memory_gib: 32,
  resource_violation: true,
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it("keeps CPU spot totals and inference filters separate", () => {
  const jump = vi.fn();
  const air = { ...d.tasks[1], type: "air" };
  expect(matches(dev, { kind: "aid" })).toBe(true);
  expect(matches({ ...dev, stage: "WAITING" }, { stage: "gpu_queue" })).toBe(
    false,
  );
  expect(matches(air, { kind: "spot" })).toBe(false);
  expect(matches(air, { q: "推理" })).toBe(true);
  render(
    <SpotSummary
      d={{ ...d, tasks: [dev, air, { ...dev, stage: "WAITING" }] }}
      jump={jump}
    />,
  );
  const button = screen.getByRole("button");
  expect(button).toHaveTextContent(
    /运行 1 台 · 排队 1 台.*8 核 · 32 GiB.*1 台超限/,
  );
  fireEvent.click(button);
  expect(jump).toHaveBeenCalledWith({ view: "tasks", kind: "spot" });
});
it("shows distinct follow and email states and opens the settings for the right task", async () => {
  vi.stubGlobal("requestAnimationFrame", () => 0);
  vi.stubGlobal("cancelAnimationFrame", () => {});
  const followed = {
    kind: "aid",
    name: dev.workload_name,
    uid: dev.workload_uid,
    queue_minutes: 60,
    events: ["policy.resources"],
  };
  vi.mocked(api).mockImplementation(async (path) =>
    path.endsWith("/capabilities")
      ? {
          enabled: true,
          events: [
            {
              code: "policy.resources",
              label: "资源配置超限",
              configured: true,
              kinds: ["aid"],
            },
          ],
        }
      : path.endsWith("/session")
        ? { email_masked: "user", csrf: "test" }
        : [followed],
  );
  render(
    <SubscriptionsProvider>
      <FollowActions workload={dev} />
    </SubscriptionsProvider>,
  );
  const star = await screen.findByRole("button", { name: /取消关注/ });
  expect(star).toHaveTextContent("已关注");
  expect(star).toHaveAttribute("aria-pressed", "true");
  const bell = screen.getByRole("button", { name: /通知设置/ });
  expect(bell).toHaveTextContent("通知已开");
  fireEvent.click(bell);
  expect(
    await screen.findByRole("checkbox", { name: "资源配置超限" }),
  ).toBeChecked();
  fireEvent.click(screen.getByLabelText("关闭邮箱面板"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
