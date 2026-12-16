import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bell } from "lucide-react";
import { useSubscriptions, request } from "../Subscriptions";
type Watch = {
  nodes: number;
  gpu: number;
  account: string | null;
  quiet: boolean;
  minutes: number;
  hours: number;
  repeat: boolean;
  expires: number;
  fired: number | null;
};
const path = "/subscriptions/capacity";
export function CapacityWatch({
  nodes,
  gpu,
  me,
}: {
  nodes: number;
  gpu: number;
  me: string;
}) {
  const s = useSubscriptions();
  const [within, limit] = useState(false),
    [quiet, silence] = useState(false),
    [repeat, again] = useState(false);
  const [minutes, hold] = useState(3),
    [hours, ttl] = useState(24),
    [message, say] = useState(""),
    [busy, setBusy] = useState(false);
  const q = useQuery({
    queryKey: ["capacity-watch", s?.email],
    queryFn: () => request<{ watch: Watch | null }>(path),
    enabled: !!s?.email && !!s.enabled && s.ready,
    gcTime: 0,
    refetchInterval: 60000,
  });
  if (!s?.enabled) return null;
  const w = q.data?.watch;
  const save = async (remove = false) => {
    setBusy(true);
    say("");
    try {
      await request(
        path,
        remove ? "DELETE" : "POST",
        remove
          ? undefined
          : {
              nodes,
              gpu,
              account: me && within ? me : null,
              quiet,
              minutes,
              hours,
              repeat,
            },
        s.csrf,
      );
      await q.refetch();
      say(remove ? "提醒已取消" : "已保存，资源满足后会发送邮件。");
    } catch {
      say("设置未成功，请刷新并检查邮箱登录状态。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel pad6">
      <h2>
        <Bell size={16} /> 资源到位提醒
      </h2>
      {!s.email ? (
        <p>
          满足队列和物理节点条件时通知我。{" "}
          <button onClick={() => s.open({ view: "login" })}>验证邮箱</button>
        </p>
      ) : (
        <>
          {w && (
            <div className="box6">
              <div className="line6">
                <b>
                  {w.nodes} 节点 × {w.gpu} 卡 · {w.repeat ? "重复" : "一次性"}
                  {w.fired && !w.repeat ? " · 已触发" : ""}
                </b>
                <button disabled={busy} onClick={() => save(true)}>
                  取消提醒
                </button>
              </div>
              <small>
                连续 {w.minutes} 分钟{w.quiet ? " · 无排队" : ""}
                {w.account ? " · " + w.account + " 组内额度" : ""} · 至{" "}
                {new Date(w.expires * 1000).toLocaleString("zh-CN")}
              </small>
            </div>
          )}
          <p>
            当 {nodes} 节点 × {gpu} 卡的队列余量和物理节点连续满足
            <select
              aria-label="持续时间"
              value={minutes}
              onChange={(e) => hold(Number(e.target.value))}
            >
              {[1, 3, 5, 10, 15].map((n) => (
                <option key={n} value={n}>
                  {n} 分钟
                </option>
              ))}
            </select>
            时，向 {s.email} 发送邮件。
          </p>
          <div className="watch6">
            <label>
              <input
                type="checkbox"
                disabled={!me}
                checked={!!me && within}
                onChange={() => limit(!within)}
              />{" "}
              组内额度充足{me ? " · " + me : "（请先选择账号）"}
            </label>
            <label>
              <input
                type="checkbox"
                checked={quiet}
                onChange={() => silence(!quiet)}
              />{" "}
              P 队列无等待任务
            </label>
            <label>
              <input
                type="checkbox"
                checked={repeat}
                onChange={() => again(!repeat)}
              />{" "}
              再次满足时提醒，至少间隔 30 分钟
            </label>
          </div>
          <div className="line6">
            <label>
              有效期{" "}
              <select
                value={hours}
                onChange={(e) => ttl(Number(e.target.value))}
              >
                {[6, 12, 24, 48, 72, 168].map((n) => (
                  <option key={n} value={n}>
                    {n} 小时
                  </option>
                ))}
              </select>
            </label>
            <button
              disabled={busy || q.isPending || q.isError}
              onClick={() => save()}
            >
              {w ? "替换当前提醒" : "创建提醒"}
            </button>
          </div>
          <small role="status">
            {q.isError
              ? "无法读取提醒，请稍后重试。"
              : message ||
                "每个邮箱在本队列保存一条资源提醒，不会自动提交任务。"}
          </small>
        </>
      )}
    </section>
  );
}
