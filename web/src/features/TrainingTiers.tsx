import { useState } from "react";
import type { Dashboard } from "../types";

export function TrainingTiers({ tiers }: { tiers: Dashboard["training_tiers"] }) {
  const [gpu, select] = useState(tiers[0].gpu);
  const [nodes, setNodes] = useState("1");
  const tier = tiers.find((item) => item.gpu === gpu) ?? tiers[0];
  const n = Number(nodes);
  const valid = /^[1-9][0-9]*$/.test(nodes) && Number.isSafeInteger(n * tier.memory_gib);
  return (
    <section className="training-tiers" id="training-tiers" aria-label="GPU 训练规格">
      <div className="tier-heading">
        <strong>每节点固定规格</strong>
        <small>{tier.machine_type}</small>
      </div>
      <div className="tier-options">
        {tiers.map((t) => (
          <button key={t.gpu} aria-pressed={t.gpu === tier.gpu}
            onClick={() => select(t.gpu)}>
            <strong>{t.gpu} 卡</strong>
            <span>{t.cpu} 核</span>
            <span>{t.memory_gib} GiB</span>
          </button>
        ))}
      </div>
      <div className="tier-total">
        <label>节点数
          <input type="number" min="1" step="1" value={nodes}
            onChange={(e) => setNodes(e.target.value)} aria-invalid={!valid} />
        </label>
        <output aria-live="polite">{valid
          ? `共 ${n * tier.gpu} 卡 · ${n * tier.cpu} 核 · ${n * tier.memory_gib} GiB`
          : "请输入有效的正整数"}</output>
      </div>
      {valid && <code>--num-nodes {n} --gpus-per-task {tier.gpu}</code>}
      <small>clusterx-exec v5.1 可自动补齐 CPU 和内存。此处仅计算申请量，实际调度以平台为准。</small>
    </section>
  );
}
