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
  const line = screen.getByText(/历史分析标明统计起点/);
  expect(line).toBeVisible();
  expect(line.closest("summary")).toHaveTextContent("v" + version + " 更新");
  const notes = line.closest("details")!;
  expect(notes.open).toBe(false);
  fireEvent.click(line);
  expect(notes.open).toBe(true);
  expect(screen.getByText(/历史分析支持按队列/)).toBeVisible();
});
it("uses deployment contacts and omits missing or invalid links", () => {
  const { container, rerender } = render(<DeveloperContact />);
  expect(container).toBeEmptyDOMElement();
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
    expect(screen.queryByRole("link")).toBeNull();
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
