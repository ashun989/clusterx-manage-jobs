import {
  ChevronDown,
  Mail,
  MessageCircle,
  CodeXml,
  ArrowUpRight,
} from "lucide-react";

const repo = "https://github.com/ashun989/clusterx-manage-jobs";
const recent = __RECENT_RELEASES__;

export function ReleaseNotes() {
  return (
    <details className="releases">
      <summary>
        <strong>v{recent[0].version} 更新</strong>
        <span>{recent[0].summary}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </summary>
      <div>
        <ol aria-label="近期更新">
          {recent.map((note) => (
            <li key={note.version}>
              <span>
                <b>v{note.version}</b>
                <time dateTime={note.date}>{note.date}</time>
              </span>
              <p>{note.detail}</p>
            </li>
          ))}
        </ol>
        <a
          href={repo + "/blob/main/web/CHANGELOG.md"}
          target="_blank"
          rel="noopener noreferrer"
        >
          完整更新记录 <ArrowUpRight size={14} aria-hidden="true" />
        </a>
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
  return (
    <footer className="developer">
      {(name || mail) && <strong>联系开发者</strong>}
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
      <a href={repo} target="_blank" rel="noopener noreferrer">
        <CodeXml size={16} aria-hidden="true" /> GitHub 开源仓库
      </a>
    </footer>
  );
}
