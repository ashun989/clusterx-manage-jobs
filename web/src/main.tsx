import React, { lazy, Suspense, useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Sun, Moon, RotateCw, Bell, Settings, Activity } from "lucide-react";
import { SubscriptionsProvider, useSubscriptions } from "./Subscriptions";
import { useMonitorData } from "./useMonitorData";
import { Account, Members } from "./features/Members";
import { Scheduling } from "./features/Scheduling";
import { Metrics, Overview } from "./features/Overview";
import { Tasks } from "./features/Tasks";
import { type Jump, warning, demo } from "./types";
import { DeveloperContact, ReleaseNotes } from "./features/BoardInfo";
import "./styles.css";
import "./board.css";
import "./planning.css";
import { Supply } from "./features/Supply";
const Planner = lazy(() =>
  import("./features/Planner").then((m) => ({ default: m.Planner })),
);
const CapacityHistory = lazy(() =>
  import("./features/CapacityHistory").then((m) => ({
    default: m.CapacityHistory,
  })),
);
const Drawer = lazy(() =>
  import("./features/Drawer").then((m) => ({ default: m.Drawer })),
);
const History = lazy(() =>
  import("./features/History").then((m) => ({ default: m.History })),
);
const Admin = lazy(() =>
  import("./AdminPanel").then((m) => ({ default: m.AdminPanel })),
);
const tabs = {
  overview: "资源总览",
  plan: "训练规划",
  tasks: "任务中心",
  members: "成员与分组",
  history: "历史分析",
};
const read = () => Object.fromEntries(new URLSearchParams(location.search));
const client = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } },
});
function Board() {
  const [f, set] = useState(read);
  const [admin, manage] = useState(false);
  const [dark, theme] = useState(
    () => localStorage.getItem("pt-monitor:theme") === "dark",
  );
  const [active, onActive] = useState(false),
    [selected, select] = useState<string>();
  const subs = useSubscriptions();
  const q = useMonitorData(),
    d = q.data;
  const key = "pt-monitor:user:" + d?.queue;
  const me = selected ?? localStorage.getItem(key) ?? "";
  const page = Object.hasOwn(tabs, f.view) ? f.view : "overview";
  useEffect(() => {
    const back = () => set(read());
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("pt-monitor:theme", dark ? "dark" : "light");
  }, [dark]);
  const jump: Jump = (params, replace = false) => {
    const url = new URL(location.href);
    url.search = "";
    if (demo) url.searchParams.set("demo", "1");
    for (const [k, v] of Object.entries(params))
      if (v && k !== "followTask" && k !== "demo") url.searchParams.set(k, v);
    if (replace) history.replaceState(null, "", url);
    else history.pushState(null, "", url);
    set(read());
    if ((params.view || "overview") !== page) window.scrollTo(0, 0);
  };
  const props = { me, active, onActive, jump };
  const choose = (u: string) => {
    select(u);
    localStorage.setItem(key, u);
    if (f.user) jump({ ...f, user: u }, true);
  };
  const quality = d?.warnings.map(warning) ?? [];
  return (
    <>
      <header className="mast">
        <div className="wrap">
          <button className="logo plain" onClick={() => jump({})}>
            <span>
              <Activity size={22} />
            </span>
            PT Monitor
          </button>
          <nav>
            {Object.entries(tabs).map(([k, v]) => (
              <button
                key={k}
                aria-current={k === page ? "page" : undefined}
                onClick={() => jump({ view: k })}
              >
                {v}
              </button>
            ))}
          </nav>
          <div className="actions">
            <button
              onClick={() => void q.refetch()}
              disabled={q.isFetching}
              aria-label="刷新"
              title="重新读取快照"
            >
              <RotateCw size={16} />
            </button>
            {subs.enabled && (
              <button
                onClick={() =>
                  subs.open({ view: subs.email ? "list" : "login" })
                }
              >
                <Bell size={16} />
                通知中心
              </button>
            )}
            <button
              aria-label={dark ? "浅色" : "深色"}
              onClick={() => theme(!dark)}
            >
              {dark ? <Sun size={17} /> : <Moon size={17} />}
            </button>
            {!demo && (
              <button
                onClick={() => manage(true)}
                aria-label="管理"
                title="管理"
              >
                <Settings size={17} />
              </button>
            )}
          </div>
        </div>
      </header>
      <main className="wrap board">
        <ReleaseNotes />
        <div className="between title">
          <div>
            <h1>{tabs[page as keyof typeof tabs]}</h1>
            <small>
              {page === "overview"
                ? "训练、推理与开发机资源"
                : "P 弹性队列 · CPU 闲时队列"}{" "}
              {demo ? "· 演示数据" : ""}
            </small>
          </div>
          {d && (
            <div
              className={
                "fresh " + (q.stale || !d.pending_complete ? "caution" : "")
              }
            >
              <i />
              {q.stale
                ? "数据延迟"
                : !d.pending_complete
                  ? "归属待核实"
                  : q.connected
                    ? "实时更新"
                    : "轮询更新"}{" "}
              · {new Date(d.generated_at).toLocaleTimeString("zh-CN")}
            </div>
          )}
        </div>
        {q.error && (
          <p role="alert" className="notice">
            同步失败 · {q.error.message}{" "}
            <button onClick={() => void q.refetch()}>重试</button>
          </p>
        )}
        {d ? (
          <>
            {!d.pending_complete && (
              <div className="notice">
                本次采集不完整，组内余量为估算值，暂停共享建议。
              </div>
            )}
            {quality.length > 0 && (
              <details className="diagnostics">
                <summary>数据质量 · {quality.length} 项提示</summary>
                {quality.map((v, i) => (
                  <p key={i}>{v}</p>
                ))}
              </details>
            )}
            {page === "overview" && (
              <>
                <Supply d={d} jump={jump} stale={q.stale} />
                <Metrics d={d} jump={jump} />
                <Scheduling d={d} jump={jump} stale={q.stale} />
                <Account d={d} {...props} choose={choose} />
                <Overview d={d} jump={jump} dark={dark} stale={q.stale} />
              </>
            )}
            {page === "tasks" && (
              <Tasks
                stale={q.stale}
                d={d}
                f={f}
                me={me}
                jump={jump}
                active={active}
              />
            )}
            {page === "members" && (
              <Members d={d} {...props} group={f.group ?? ""} />
            )}
            <Suspense fallback={<div className="empty">加载中…</div>}>
              {page === "plan" && (
                <Planner
                  d={d}
                  f={f}
                  me={me}
                  choose={choose}
                  stale={q.stale}
                  jump={jump}
                />
              )}
              {page === "history" && f.mode === "capacity" && (
                <CapacityHistory d={d} f={f} jump={jump} />
              )}
              {page === "history" && f.mode !== "capacity" && (
                <History d={d} f={f} jump={jump} dark={dark} />
              )}
              {f.task && (
                <Drawer
                  key={f.task}
                  uid={f.task}
                  d={d}
                  stale={q.stale}
                  jump={(params) => jump({ ...f, ...params })}
                  sid={d.snapshot_id}
                  close={() => jump({ ...f, task: "" }, true)}
                />
              )}
            </Suspense>
          </>
        ) : (
          !q.error && <p className="empty">正在读取队列快照…</p>
        )}
        <DeveloperContact />
        {admin && (
          <Suspense fallback={null}>
            <Admin
              elastic
              close={() => manage(false)}
              onConfigured={() => void q.refetch()}
            />
          </Suspense>
        )}
      </main>
    </>
  );
}
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <SubscriptionsProvider>
        <Board />
      </SubscriptionsProvider>
    </QueryClientProvider>
  </React.StrictMode>,
);
