# Clusterx Manage Jobs with Monitor

通过 Agent Skill（Codex / Antigravity）管理 Clusterx 训练任务，
通过 Monitor 只读观察 PT 弹性队列与同一工作区的 CPU 闲时开发机。
Monitor 不创建、停止或修改 Clusterx 任务；任务生命周期仍由 Clusterx wrapper
负责。

## 训练规划与资源提醒

在「训练规划」选择节点数和每节点 GPU 数，查看队列 GPU、CPU、内存余量和共享池内能同时满足规格的不同物理节点数。组内软配额单独展示。估算基于同一份快照，无法预留资源或保证调度成功。

「节点分布」仅展示匿名余量。「容量历史」按有效快照计算满足比例，采集缺口不计为零。验证邮箱后可订阅持续满足指定规格的提醒。

命令行支持 `capacity`、`pool`、`plan` 和 `availability`，详见[训练规划说明](skills/clusterx-manage-jobs/references/planning.md)。

## 组件与文档

| 组件 | 内容 | 文档 |
| --- | --- | --- |
| Server | Monitor API、弹性队列采集、分组软配额和邮件提醒 | [server/README.md](server/README.md) |
| Client | Monitor CLI、Clusterx wrapper、preflight 和脱敏工具 | [client/README.md](client/README.md) |
| Web | 监控面板和管理员配置界面 | [web/README.md](web/README.md) |
| Skill | Agent（Codex / Antigravity）使用规则、Clusterx 参考和配置指导 | [skills/clusterx-manage-jobs/SKILL.md](skills/clusterx-manage-jobs/SKILL.md) |
| Deployment | Docker、systemd 和跨组件部署 | [deploy/README.md](deploy/README.md) |
| Chrome extension | 开发机创建页配置填充 | [chrome-extension/README.md](chrome-extension/README.md) |
| Smoke projects | 集群资源和存储验证项目 | [smoke-projects/README.md](smoke-projects/README.md) |

跨组件开发和发布流程见 [docs/development.md](docs/development.md) 与
[docs/release.md](docs/release.md)。历史问题记录位于 [docs/](docs/)。

## 布局

```text
server/                         Monitor Server Python package
client/                         Monitor Client Python package
web/                            React/TypeScript dashboard
skills/clusterx-manage-jobs/    Agent Skill package (Codex / Antigravity)
deploy/                         Docker and systemd templates
config/                         example and local ignored configuration
scripts/                        release and maintenance helpers
tmp/                            ignored local build and deployment helpers
tests/                          simulated-gateway tests
smoke-projects/                 optional cluster validation projects
chrome-extension/               development-page browser extension
```

Server、Web、Client 和 Skill 各自维护自己的 `VERSION` 文件；组件 README 不复制
具体版本号。使用 `scripts/check_versions.py` 检查 VERSION、包元数据和 Web 元数据。

## 项目边界

- Server 以配置的 PT 弹性队列为主，单独统计同工作区的 CPU 闲时开发机。
- Monitor 只读观察和分析资源与任务；任务生命周期由 Clusterx wrapper 负责。
- 真实 Clusterx 配置、管理员配置、私有分组和本地策略属于本机部署数据，不得提交。

队列额度、共享提醒和 CLI 使用方法请以 [Server](server/README.md)、[Client](client/README.md)、
[Web](web/README.md) 及 [Skill](skills/clusterx-manage-jobs/SKILL.md) 文档为准。

## GPU 训练规格

P 弹性队列的 `n2ls.ie.i60b` 机型支持每节点 1、2、4 或 8 卡，每卡固定 14 核、120 GiB。
在看板「训练规格」中可按节点数计算总量。`clusterx-preflight --json` 输出当前档位。
`clusterx-exec` 会补齐省略的 CPU 和内存，并在调用 Clusterx 前拒绝不匹配的申请。

```bash
clusterx-exec --preview -- run -N 2 --gpus-per-task 4 bash /shared/train.sh
```

上例每节点 4 卡、56 核、480 GiB，两节点合计 8 卡、112 核、960 GiB。
纯 CPU 训练、开发机和推理任务沿用各自规则。

## PT 双队列看板

Monitor 5 将 P 弹性队列和 CPU 闲时队列分开计量。总览中的开发机台数按闲时队列剩余 CPU 和内存、0 GPU 单机上限估算，实际调度由平台决定。
历史分析支持队列、组和成员的资源用量、排队、超限与开发机台时，标注实际覆盖时间，可导出 CSV。新指标从 v5 开始采样，原有 GPU 排名保留。
旧版 reserved 队列实现保留在 Git 标签 `pt-reserved-v2.3.0`。
任务中心可按队列、任务类型、组、成员、状态或实际落点查询。通知中心支持手动关注，或验证邮箱后选择一个账号自动关注。
“我的用量”默认列出各组配置的全部成员和当前有任务的未分组账号。空闲成员也能查看组内用量和软配额余量。
点击组名查看成员明细，可切换到“仅活跃成员”。选择账号会在本机记住偏好。点击任务可查看每卡指标、实例和日志，或通过邮箱关注任务。
管理员可编辑分组成员与 GPU 软配额。其他组有持续的未满足需求时才提示超额组协调。
平台调度和任务生命周期始终由 Clusterx 管理。

## 快速开始

组件安装、配置和运行命令请使用上表中的组件文档。仓库级验证命令如下：

```bash
pytest -q
(cd web && npm test -- --run && npm run build)
(cd chrome-extension && npm test && npm run build)
python3 scripts/check_versions.py
```

发布四个独立组件请参阅 [docs/release.md](docs/release.md)。

## P 弹性队列排队诊断

看板在每次采集时读取队列的 `properties.advanced_settings.dequeue_strategy`。总览显示策略、受影响任务数与待分配卡数。点击任务名查看资源缺口，或通过任务列表的「受排队策略限制」筛选查看受影响的任务。优先级按最高、高、普通排序。

- 均衡策略（BALANCED）下，高优先级任务等待资源时低优先级任务暂缓调度。同级按资源分配率调度，看板不猜测同级顺序。
- 强优先级（STRONG_PRIORITY）下，低优先级任务同样等待。同级按提交时间先后调度，时间相同的任务不互相判定阻塞。
- 高分配率（HIGH_UTILIZATION）允许低优先级任务利用高优先级任务暂时无法使用的资源。

阻塞提示来自同一快照内的规则推断。计算仅涉及 P 弹性队列仍需 GPU 的排队任务，部分分配只统计剩余需求。任务详情保留独立的资源检查，调度结果以平台事件为准。策略未知、采集不完整或排队任务优先级缺失时暂停推断。分组协调不重复计入因策略暂缓的需求。
