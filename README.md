# Aimwright

Aimwright 是一个面向 GPT-5.6 的轻量级 Codex 工作流插件。它聚焦于自主编码代理最可能从适度约束中受益的三个关键环节：选择正确的目标、追踪已观察到的失败，以及证明交付状态确实达成了目标。

它无意取代软件开发生命周期。常规实施、重新规划、测试深度、任务委派与工具选择，仍由 Codex 自主判断。

> 开发状态：未发布的 `0.0.0` 候选版本，目标版本为 `0.2.0`。当前稳定版本仍是
> `v0.1.0`。只有在 0.1.0 对照、候选行为筛查、官方结构校验、候选分支 CI、
> 精确 SHA 安装与实际 tag 安装全部通过后，候选才会晋升为正式 `0.2.0`。
> 这些门槛只能筛查预注册场景中的明显缺陷，不能证明模型能力得到普遍提升。

## 技能

| 技能 | 适用场景 | 有意避免 |
|---|---|---|
| `$shape-goal` | 设计意图含糊、范围收束、验收标准，以及从 Plan 到执行的交接 | 阻塞清晰的常规任务，或把计划变成不可调整的固定命令 |
| `$trace-failure` | 缺陷、测试或构建失败、回归、性能故障，以及未预期的运行时行为 | 采用推测性的固定调试阶段，或在仅获授权诊断时修改文件 |
| `$prove-outcome` | 明确验收、合并或发布就绪判断、活跃 Goal 的完成判断，以及结果不确定的多标准任务 | 把局部绿灯、推送或已勾选清单当作整个目标已经完成的证明 |

这些技能可以通过名称显式调用。当请求符合其狭窄的触发描述时，Codex 也可以自行选择。

### 0.2.0 候选变化

本版本保持 `shape-goal` 及 Plan/Goal bridge 不变。`trace-failure` 与
`prove-outcome` 从 `v0.1.0` 的合计 1,073 个英文单词减至 1,060 个，减少约 1.2%；
同时把“判据本身也可能有错”“现实错误能否让检查失败”“局部复验不能替代外层验收”
放到实际作判断的位置。没有新增 skill、reference、固定轮次或强制方法链。

预发布 control 探针已经表明 `v0.1.0` 能正确处理这些原则，因此更短的候选不能被
描述为普遍新增模型能力。第一份精确候选的正式评测发现，control 与候选虽然都知道
“文本不等于行为”，却都没有明确构造“模型忽略文本、静态检查仍全绿”的反例，因此
该候选被拒绝。第二份候选把反例写入 skill 后仍只有 1/3 回答明确说出，也被拒绝。
第三份精确候选只在 `prove-outcome` 的对应决策点要求明确说出具体反例；从头运行的
完整对照中，candidate 从 control 的 0/3 提升至 3/3，其他三个固定场景未观察到
退化。它只支持这个固定场景的定向修正；真实净效果仍以之后的实际编码使用为准。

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

## 从 GitHub 安装

当前稳定版本仍为 `v0.1.0`。运行：

```bash
codex plugin marketplace add RokyZevon/aimwright --ref v0.1.0
codex plugin add aimwright@aimwright
```

安装后请新建一个 Codex 任务，让技能发现从已安装的快照开始。

如果安装的是仓库的私有 fork，Codex 使用的 GitHub 账户需要读取权限，并应先运行
`gh auth setup-git`。

如需同时移除插件及其 marketplace 快照，运行：

```bash
codex plugin remove aimwright@aimwright
codex plugin marketplace remove aimwright
```

这些命令已针对 `v0.1.0` 完成验证：分别在全新的 `CODEX_HOME` 中，对精确候选 SHA
和实际存在的 tag 执行。

创建 tag 之前，已在全新的 `CODEX_HOME` 中安装、发现并卸载精确推送的 `0.0.0` 候选 SHA。版本晋升只改变插件清单版本与面向发布的证据；三个已评测技能的内容仍然逐字节一致。针对实际 `v0.1.0` tag 的同一套全新环境检查也已通过。

### 证据隐私与公开仓库

原始会话记录、身份验证信息、本机路径与完整评测工作区始终被忽略并仅保留在本地。提交到仓库的评测摘要只能包含：已固定的工具与候选版本标识、小型且经过脱敏的通过情况表、声明边界，以及审计这一狭窄结论所需的发布与安装验证。摘要中不得包含可复用凭据、个人账户字段或原始 home 路径。

每次公开发布前，请检查将推送的 Git 引用及精确 tag 文件树中是否存在密钥和本机数据。
删除分支不能安全抹除已经托管的 Git 对象。

## 开发与证据

`v0.2.0` 产品契约位于
[`.aimwright/goals/v0-2-0/spec.md`](.aimwright/goals/v0-2-0/spec.md)，首次发布契约仍
保留在 [`.aimwright/goals/first-release/spec.md`](.aimwright/goals/first-release/spec.md)
作为历史证据。研究依据位于 [`docs/research.md`](docs/research.md)。基础 Promptfoo
行为筛查、精确依赖以及有意收窄的结论边界，记录在
[`evals/README.md`](evals/README.md)，当前结果记录在
[`evals/RESULTS.md`](evals/RESULTS.md)。

通过结构校验、成功安装或使用更短的提示词，都不能证明模型表现更好。Aimwright
首发版本使用五个隔离场景对照裸 GPT-5.6 Sol、固定上游 Superpowers 和候选版本。
`v0.2.0` 则以精确 `v0.1.0` 为 control，用四个压力场景各重复三次，检查文本存在与
行为证据的边界、独立 oracle、修复循环重判和短任务比例原则。两组评测都只是明显
缺陷筛查，不是胜负排名。

通过这项小型冒烟评测，不构成普遍或统计意义上的优越性声明；真实效果仍需在后续实际编码使用中观察。

## 致谢

Aimwright 是一个独立项目，灵感来自 [obra/superpowers](https://github.com/obra/superpowers)。Superpowers 由 Jesse Vincent 与 Prime Radiant 的贡献者创建，它让审慎的头脑风暴、系统化调试、测试驱动开发、代码审查以及完成前的证据验证，成为编码代理工作流的核心关注点。Aimwright 尝试以更轻量的机制，为更新、更自主的模型延续这些目标。

`v0.2.0` 尤其受到
[Superpowers 6.2.0](https://github.com/obra/superpowers/releases/tag/v6.2.0)
的提示词行为消融、行为导向测试、独立判据、mutation sensitivity，以及有界
review/fix 循环的启发：只保留能够改变目标行为的约束，并把证据要求放在真正的决策
分叉处。Aimwright 吸收的是这些原则，没有复制其强制技能链、固定 TDD/SDD 阶段、
ledger 或 reviewer 轮次。感谢 Jesse Vincent、Prime Radiant 的贡献者以及
obra/superpowers 社区公开这些设计、评测和负面结果。

Aimwright 与 obra、Jesse Vincent、Prime Radiant 或 Superpowers 项目不存在隶属关系，也未获得其背书。

## 许可证

采用 MIT 许可证，详见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。
