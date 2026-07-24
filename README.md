# Aimwright

Aimwright 是一个面向 GPT-5.6 的轻量级 Codex 工作流插件。它聚焦于自主编码代理最可能从适度约束中受益的三个关键环节：选择正确的目标、追踪已观察到的失败，以及证明交付状态确实达成了目标。

它无意取代软件开发生命周期。常规实施、重新规划、测试深度、任务委派与工具选择，仍由 Codex 自主判断。

> 当前版本：`0.1.0`。该版本仅在官方结构校验、基础 Promptfoo 非退化冒烟评测、安全边界审查、候选版本 CI，以及基于精确 SHA 的私有安装流程全部通过后才晋升发布。通过这些门槛只能筛查明显缺陷，不能证明模型能力得到普遍提升。

## 技能

| 技能 | 适用场景 | 有意避免 |
|---|---|---|
| `$shape-goal` | 设计意图含糊、范围收束、验收标准，以及从 Plan 到执行的交接 | 阻塞清晰的常规任务，或把计划变成不可调整的固定命令 |
| `$trace-failure` | 缺陷、测试或构建失败、回归、性能故障，以及未预期的运行时行为 | 采用推测性的固定调试阶段，或在仅获授权诊断时修改文件 |
| `$prove-outcome` | 明确验收、合并或发布就绪判断、活跃 Goal 的完成判断，以及结果不确定的多标准任务 | 把局部绿灯、推送或已勾选清单当作整个目标已经完成的证明 |

这些技能可以通过名称显式调用。当请求符合其狭窄的触发描述时，Codex 也可以自行选择。

## Plan、Default 与 Goal

Aimwright 遵循 Codex 的原生模型：

- 界面中的 Goal 模式定义一个任务最外层的目标与完成契约；
- Plan 模式负责调查、解决会实质影响结果的选择，并定义验收标准；
- Default 模式负责实施、依据证据调整路径，并进行验证。

Goal 是权威约束，计划只是当前的执行假设。如果仓库的现实情况已经让原路径失效，但目标或授权边界没有改变，Codex 应重新规划并继续，而不是机械执行过时的清单。

当 Codex 使用 Plan 或 Default 协作模式时，Goal 可以继续保持活跃。Aimwright 可以建议退出 Plan 模式，或设置、编辑 Goal；但它不会假装一段 Markdown 回复已经切换了 Codex 模式，而且仅要求规划的请求永远不构成实施授权。

## 可选的持久化规划文件

大多数工作都不需要规划文件。对于确实会长期持续、跨 task、容易经历上下文压缩、风险较高或需要审计的工作，请优先遵守仓库已有约定；若没有合适约定，可在相关仓库根目录下使用：

```text
<relevant-repo-root>/.aimwright/goals/<goal-slug>/
├── spec.md   # 稳定的目标、边界与验收契约
└── plan.md   # 可修订的路径、已否决方案、证据缺口与下一里程碑
```

不要为短任务创建这些文件，也不要从“仅做规划”的请求中推断出写入文件的权限。会改变契约的纠正应写入 `spec.md`；路径调整与失败方案应写入 `plan.md`。计划执行完毕不等于 Goal 已经完成。

## 从私有仓库安装

Codex 使用的 GitHub 账户必须具有该私有仓库的读取权限。配置好 GitHub CLI 身份验证后，运行：

```bash
gh auth setup-git
codex plugin marketplace add RokyZevon/aimwright --ref v0.1.0
codex plugin add aimwright@aimwright
```

安装后请新建一个 Codex 任务，让技能发现从已安装的快照开始。

如需同时移除插件及其 marketplace 快照，运行：

```bash
codex plugin remove aimwright@aimwright
codex plugin marketplace remove aimwright
```

这些命令已针对 `v0.1.0` 完成验证：分别在全新的 `CODEX_HOME` 中，对精确的私有候选 SHA 和实际存在的私有 tag 执行。

创建 tag 之前，已在全新的 `CODEX_HOME` 中安装、发现并卸载精确推送的 `0.0.0` 候选 SHA。版本晋升只改变插件清单版本与面向发布的证据；三个已评测技能的内容仍然逐字节一致。针对实际 `v0.1.0` tag 的同一套全新环境检查也已通过。

### 证据隐私与未来公开仓库

原始会话记录、身份验证信息、本机路径与完整评测工作区始终被忽略并仅保留在本地。提交到仓库的评测摘要只能包含：已固定的工具与候选版本标识、小型且经过脱敏的通过情况表、声明边界，以及审计这一狭窄结论所需的发布与安装验证。摘要中不得包含可复用凭据、个人账户字段或原始 home 路径。

在将仓库设为公开之前，请检查每一个 Git 引用及精确 tag 的文件树中是否存在密钥和本机数据。私有仓库不能替代这项审查；删除分支也不能安全抹除已经托管的 Git 对象。

## 开发与证据

产品契约位于 [`.aimwright/goals/first-release/spec.md`](.aimwright/goals/first-release/spec.md)，研究依据位于 [`docs/research.md`](docs/research.md)。基础 Promptfoo 冒烟评测、它的精确依赖以及有意收窄的结论边界，记录在 [`evals/README.md`](evals/README.md)。

通过结构校验、成功安装或使用更短的提示词，都不能证明模型表现更好。Aimwright 首发版本使用五个相互隔离且条件匹配的冒烟场景，对照裸 GPT-5.6 Sol、固定版本的上游 Superpowers，以及精确的 Aimwright 候选版本。它们只用于筛查明显的技能路由、机械执行过时计划、越权、虚假完成和短任务比例失当等缺陷。

通过这项小型冒烟评测，不构成普遍或统计意义上的优越性声明；真实效果仍需在后续实际编码使用中观察。

## 致谢

Aimwright 是一个独立项目，灵感来自 [obra/superpowers](https://github.com/obra/superpowers)。Superpowers 由 Jesse Vincent 与 Prime Radiant 的贡献者创建，它让审慎的头脑风暴、系统化调试、测试驱动开发、代码审查以及完成前的证据验证，成为编码代理工作流的核心关注点。Aimwright 尝试以更轻量的机制，为更新、更自主的模型延续这些目标。

Aimwright 与 obra、Jesse Vincent、Prime Radiant 或 Superpowers 项目不存在隶属关系，也未获得其背书。

## 许可证

采用 MIT 许可证，详见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。
