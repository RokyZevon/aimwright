# Aimwright

[English](README.md)

Aimwright 是一个面向 GPT-5.6 的轻量级 Codex 工作流插件。它在三个高杠杆环节加入
适度约束：收束正确目标、追踪已观察到的失败，以及证明交付状态确实满足预期结果。

它不是一套软件开发生命周期。如何实施、重新规划、测试、委派和使用工具，仍由
Codex 根据当前任务自主判断。

> 开发状态：插件清单暂时保持 `0.0.0`，未发布的 `v0.2.1` 补丁正在验收；当前最新
> 稳定版本仍为 `v0.2.0`。

## 技能

| 技能 | 适用场景 | 有意避免 |
|---|---|---|
| `$shape-goal` | 存在实质设计歧义、需要可度量的完成契约，或需要从 Plan/Default 交接到原生 Goal | 阻塞清晰的常规工作，或把计划变成固定命令 |
| `$trace-failure` | 缺陷、测试或构建失败、回归、性能故障，以及未预期的运行时行为 | 采用推测性的固定调试阶段，或在仅获授权诊断时修改文件 |
| `$prove-outcome` | 明确验收、合并或发布就绪判断、活跃 Goal 完成判断，以及证据不确定的多标准任务 | 把局部绿灯、推送或已勾选清单当作整个目标已经完成的证明 |

这些技能可以通过名称显式调用。当请求符合其狭窄的触发描述时，Codex 也可以自行
选择。

## v0.2.1 补丁范围

本补丁只修复 `v0.2.0` 实际使用中发现的两个问题：

- 从 Default 选择 Aimwright 时，`shape-goal` 现在会判断一个目标已经清晰、但完成
  契约复杂的任务是否值得使用原生 Goal；它不会强制先进入 Plan 或进行泛化头脑风暴。
- Aimwright 自己拥有的持久化 Goal 文档统一使用正向命名空间：
  `<relevant-repo-root>/.aimwright/goals/<goal-slug>/`。

本补丁不重新设计 Aimwright。它继续保持三个现有技能，不新增 hook、MCP、app、固定
生命周期、强制 TDD 或 reviewer 轮次。

## Plan、Default 与 Goal

Aimwright 将两个判断分开：

- 目标结果是否仍需收束；
- 原生 Goal 是否能显著降低“把局部进展误报为整个任务完成”的风险。

因此，目标清晰的任务可以直接获得 Goal 保护，不必先进入 Plan；反过来，仅仅存在
歧义也不意味着所有任务都值得创建 Goal。Goal 保存稳定的结果、约束和验收契约，
plan 只是可修订的执行假设。

Aimwright 会复用仍然匹配的活跃 Goal。改变 Goal 状态前，如果宿主支持检查，它会先
确定当前状态；无法获知时，提案保持条件性。Goal 状态变化必须位于当前请求授予的
权限范围内。

## 可选的持久化文档

大多数工作都不需要规划文件。对于确实会长期持续、跨 task、容易经历上下文压缩、
风险较高、需要审计或用户明确要求文档化的工作，Aimwright 自有文档使用：

```text
<relevant-repo-root>/.aimwright/goals/<goal-slug>/
├── spec.md
└── plan.md
```

`spec.md` 保存稳定结果、范围、约束、授权、会改变契约的纠正和必需验收证据。
`plan.md` 保存当前事实、假设、可修订路线、失败或否决方案、下一里程碑、证据缺口和
重规划触发条件。完成 plan 不等于完成 Goal。

## 从 GitHub 安装

当前最新稳定版本为 `v0.2.0`：

```bash
codex plugin marketplace add RokyZevon/aimwright --ref v0.2.0
codex plugin add aimwright@aimwright
```

安装后请新建一个 Codex 任务，让技能发现从已安装快照开始。若安装私有 fork，Codex
使用的 GitHub 账户需要读取权限，并应先运行 `gh auth setup-git`。

如需同时移除插件及其 marketplace：

```bash
codex plugin remove aimwright@aimwright
codex plugin marketplace remove aimwright
```

## 开发与证据

`v0.2.1` 补丁契约位于
[`.aimwright/goals/v0-2-1/`](.aimwright/goals/v0-2-1/)。研究依据位于
[`docs/research.md`](docs/research.md)，轻量 Promptfoo 配置及其有意收窄的结果位于
[`evals/README.md`](evals/README.md) 和 [`evals/RESULTS.md`](evals/RESULTS.md)。

结构校验、成功安装或小型行为筛查都不能证明 Aimwright 普遍增强 GPT-5.6。这里的
评测只是有边界的缺陷与非退化筛查；真实净效果仍须由后续实际编码使用判断。

原始会话、凭据、本机路径和完整评测工作区只保留在本地。公开证据仅包含审计发布
所需的版本身份、结果摘要、声明边界和安装检查。

## 致谢

Aimwright 是一个独立项目，灵感来自
[obra/superpowers](https://github.com/obra/superpowers)。Superpowers 由 Jesse
Vincent 与 Prime Radiant 的贡献者创建，它让审慎的头脑风暴、系统化调试、测试驱动
开发、代码审查以及完成前的证据验证，成为编码代理工作流的核心关注点。Aimwright
尝试以更轻量的机制，为更新、更自主的模型延续这些目标。

`v0.2.0` 尤其受到
[Superpowers 6.2.0](https://github.com/obra/superpowers/releases/tag/v6.2.0)
的提示词行为消融、行为导向测试、独立判据、mutation sensitivity 和有界
review/fix 循环启发。Aimwright 吸收这些原则，但没有复制其强制技能链、固定
TDD/SDD 阶段、ledger 或 reviewer 轮次。

Aimwright 与 obra、Jesse Vincent、Prime Radiant 或 Superpowers 项目不存在隶属
关系，也未获得其背书。

## 许可证

采用 MIT 许可证，详见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。
