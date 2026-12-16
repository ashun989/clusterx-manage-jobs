import { ChevronDown, Mail, MessageCircle } from "lucide-react";
import { version } from "../../package.json";

export function ReleaseNotes() {
  return (
    <details className="releases">
      <summary>
        <strong>v{version} 更新</strong>
        <span>历史分析标明统计起点，资源超限提示显示申请量与上限</span>
        <ChevronDown size={16} aria-hidden="true" />
      </summary>
      <div>
        <h2>v{version} · 2026-12-16</h2>
        <p>
          补齐无 GPU
          遥测的开发机规格检查。任务列表标记资源超限，点开可查看具体数值。队列和分组统计分别显示起点。
        </p>
        <h2>v4.0.1 · 2026-12-16</h2>
        <p>各页面顶部可查看更新记录，页脚可通过飞书或邮件联系开发者。</p>
        <h2>v4.0.0 · 2026-12-16</h2>
        <ul>
          <li>
            「我的用量」默认列出全部成员，没有任务也能查看所在组的用量与剩余额度。
          </li>
          <li>在任务中心点开任务，可查看每张卡的指标、任务事件和日志。</li>
          <li>
            历史分析支持按队列、分组和个人查看 GPU 卡时与利用率，并导出 CSV。
          </li>
        </ul>
      </div>
    </details>
  );
}

export function DeveloperContact() {
  const contact = window.__CLUSTERX_MONITOR_CONFIG__?.developer;
  const id = contact?.feishuOpenId?.trim();
  const name = contact?.name?.trim();
  const email = contact?.email?.trim();
  const chat =
    id && /^ou_[a-zA-Z0-9_-]+$/.test(id)
      ? "https://applink.feishu.cn/client/chat/open?openId=" +
        encodeURIComponent(id)
      : undefined;
  const mail =
    email && /^[^\s@?#%]+@[^\s@?#%]+$/.test(email) ? email : undefined;
  if (!name && !mail) return null;
  return (
    <footer className="developer">
      <strong>联系开发者</strong>
      {name &&
        (chat ? (
          <a href={chat} target="_blank" rel="noopener noreferrer">
            <MessageCircle size={15} aria-hidden="true" />
            飞书 · {name}
          </a>
        ) : (
          <span>飞书 · {name}</span>
        ))}
      {mail && (
        <a href={"mailto:" + mail}>
          <Mail size={15} aria-hidden="true" />
          <span>{mail}</span>
        </a>
      )}
    </footer>
  );
}
