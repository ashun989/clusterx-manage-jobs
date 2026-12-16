import { useId, useState } from "react";
import { ChevronDown } from "lucide-react";
import { duration, type Dashboard, type Jump } from "../types";

type Alert = Dashboard["alerts"][number];
type Event = NonNullable<Alert["sharing"]>;

export function SharingRow({
  d,
  event,
  message,
  jump,
}: {
  d: Dashboard;
  event: Event;
  message: string;
  jump: Jump;
}) {
  const id = useId();
  const [open, toggle] = useState(false);
  const shared = event.excess_groups.length > 0;
  const groups = new Map(d.groups.map((g) => [g.group, g]));
  function link(name: string) {
    return (
      <button
        className="plain"
        onClick={() => jump({ view: "members", group: name })}
      >
        {name}
      </button>
    );
  }
  return (
    <li className="sharing-event">
      <button
        className="attention-row plain"
        aria-controls={id}
        aria-expanded={open}
        onClick={() => toggle(!open)}
      >
        <span
          className="attention-label"
          data-level={shared ? "warning" : "info"}
        >
          {shared ? "分组协调" : "资源瓶颈"}
        </span>
        <span className="sharing-message">{message}</span>
        <span className="sharing-toggle">
          {open ? "收起" : "查看详情"}{" "}
          <ChevronDown size={15} aria-hidden="true" />
        </span>
      </button>
      <div id={id} hidden={!open} className="sharing-details">
        <div className="sharing-grid">
          <table>
            <caption>配额内排队需求</caption>
            <thead>
              <tr>
                <th>分组</th>
                <th>软配额</th>
                <th>已用</th>
                <th>等待</th>
                <th>最长等待</th>
              </tr>
            </thead>
            <tbody>
              {event.demand.map((row) => {
                const g = groups.get(row.group);
                if (!g) return null;
                return (
                  <tr key={row.group}>
                    <td>
                      {link(g.group)}
                      {row.reasons.length > 0 && (
                        <small>{row.reasons.join("、")}</small>
                      )}
                    </td>
                    <td>{g.gpu_quota}</td>
                    <td>{g.allocated_gpu}</td>
                    <td>
                      <strong>{row.waiting_gpu}</strong>
                    </td>
                    <td>{duration(row.longest_seconds)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {shared && (
            <table>
              <caption>超额使用</caption>
              <thead>
                <tr>
                  <th>分组</th>
                  <th>软配额</th>
                  <th>已用</th>
                  <th>超额</th>
                </tr>
              </thead>
              <tbody>
                {event.excess_groups.map((name) => {
                  const g = groups.get(name);
                  if (!g) return null;
                  return (
                    <tr key={name}>
                      <td>{link(name)}</td>
                      <td>{g.gpu_quota}</td>
                      <td>{g.allocated_gpu}</td>
                      <td>
                        <strong>+{g.extra_gpu}</strong>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        <p>
          GPU 数量以卡计。只统计等待满 {d.min_wait_minutes}{" "}
          分钟的未分配需求，每组最多计入其剩余软配额。
          {shared
            ? "软配额允许弹性共享，请相关分组按实际需求自主协调。"
            : "排队原因依据当前资源快照估算，实际调度以平台为准。"}
        </p>
      </div>
    </li>
  );
}
