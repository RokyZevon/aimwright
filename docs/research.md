# 研究依据

研究快照：2026-07-23

Aimwright 建立在一个明确的假设之上：GPT-5.6 能从目标收束、失败调查和结果验收这几个关键环节的聚焦辅助中受益，但宽泛的工作流控制可能重复模型已有的能力，甚至抑制这些能力。本文件记录这一假设的依据；它不是有效性证据。

## 当前 OpenAI 指导

当前的 GPT-5.6 指导强调理解意图：应向模型说明底层结果、领域上下文、硬约束、审批边界和成功标准，而不是预先规定每一步。指导还建议采用精简的提示词、单一且权威的自主性策略、简化的工具，以及针对实际工作负载开展有代表性的评估。在一组内部编码代理样本中，OpenAI 报告称，更精简的系统提示词使评估分数提高了约 10–15%，总 token 数减少了 41–66%，成本减少了 33–67%。OpenAI 将这些区间描述为方向性结果，并指出应在应用自身有代表性的任务上进行验证；Aimwright 不把它们视为承诺的收益。

Codex 文档将 Plan 和 Default 描述为协作模式，将 Goal 描述为独立的任务级目标与完成生命周期。对于尚不明确的长任务，官方指导建议先使用 Plan 调查并提炼出可度量的目标，再设置 Goal 以持续自主执行。一个 Goal 应表达 Outcome（目标结果）、Constraints（约束）和 Verification（验证）。

来源：

- [GPT-5.6 模型指导](https://developers.openai.com/api/docs/guides/model-guidance?model=gpt-5.6)
- [Codex 长任务](https://learn.chatgpt.com/docs/long-running-work)
- [Codex 最佳实践](https://learn.chatgpt.com/guides/best-practices)
- [Codex 开发者命令](https://learn.chatgpt.com/docs/developer-commands?surface=cli)
- [Codex skills](https://learn.chatgpt.com/docs/build-skills)
- [ExecPlans Cookbook](https://developers.openai.com/cookbook/articles/codex_exec_plans)
- [Superpowers v6.1.1 release](https://github.com/obra/superpowers/releases/tag/v6.1.1)
- [Superpowers v6.1.0 release](https://github.com/obra/superpowers/releases/tag/v6.1.0)

## Superpowers 做对了什么

对照基线是 obra/superpowers v6.1.1，提交为 `d884ae04edebef577e82ff7c4e143debd0bbec99`。

这是本研究快照时间点的最新上游发布版本，并非为了便于批评而选择的旧版本。Superpowers 6.1.0 本身已经压缩了始终加载的引导指令，移除了那些重复说明现代代理早已掌握行为的冗长工具映射，并移除了 Codex 的 session-start hook；Codex 已具备原生技能发现能力，而该引导 hook 会使使用体验变差。随后，版本 6.1.1 修复了 Codex 打包问题，确保已移除的 hook 不会被意外重新发现。这些改动与 Aimwright 的方向一致；但其余的 `using-superpowers` 和工作流技能仍然施加了远比本项目预期更宽泛的强制方法论。

应保留的有价值意图：

- 通过设计工作避免实现错误的结果；
- 质疑假设，并比较真实可行的替代方案；
- 调查原因，而不是不断叠加针对表象症状的补丁；
- 将测试用作行为与因果证据；
- 审查实质性风险，而不是把产出代码等同于质量；
- 在宣称完成前要求取得新鲜证据；
- 对真正复杂的工作采用结构化方法。

Aimwright 未采用的机制：

- 无条件或近乎无条件触发 bootstrap；
- 固定的头脑风暴 → 计划 → worktree → TDD → 实施 → 审查 → 收尾链条；
- 固定问题数量、方案数量、逐节审批、微步骤大小或提交节奏；
- 在仓库证据已经推翻计划后仍要求服从计划；
- 普遍强制 TDD，或设置审查代理/子代理门槛；
- 自动创建 worktree、提交、推送，或自动展示分支收尾菜单；
- 将流程语言道德化，或把遵守方法论当作正确性。

### 逐项技能取舍

固定版本的 Superpowers 语料包含 14 个 `SKILL.md` 文件，约 18,500 个英文单词。这只是源文件规模对比，并不声称每一轮都会注入全部内容。Aimwright 的三个运行时技能合计约 1,700 个英文单词。设计决策并不是“越短就必然越好”，而是仅保留那些预期价值高于其对 GPT-5.6 造成的路由和指令成本的干预。

| Superpowers 领域 | 保留的有价值意图 | 未沿用的机制 |
|---|---|---|
| `using-superpowers` | 让有用的技术容易被发现 | 每次回复前检查技能、1% 触发规则，以及强制赋予流程类技能更高优先级 |
| `brainstorming` | 检查上下文、发现真实结果、质疑手段并定义成功标准 | 对每项创造性变更设置硬性门槛、固定方案数量、每节都要审批、强制编写规格和提交，以及强制转入下一个技能 |
| `writing-plans` + `executing-plans` | 为真正复杂的工作建立结构，并批判性复核执行路径 | 两至五分钟的微步骤、普遍强制 TDD 和提交、严格服从计划，以及强制的 worktree、审查和收尾链条 |
| `using-git-worktrees` + `finishing-a-development-branch` | 隔离并行工作，并区分本地、分支、PR、tag 和发布状态 | 在正常执行前强制履行 worktree 仪式、固定的完成菜单，以及与用户所要求结果无关的工作流操作 |
| `test-driven-development` | 当 red/green 证据能够证明判定标准有效并保护行为时使用它 | 一条只有经过许可才可例外的“铁律”、删除测试前已经编写的有效代码，以及把测试顺序视作正确性 |
| `systematic-debugging` | 复现问题、追踪最早出现的偏差，并检验可证伪的原因 | 在原因已经确定，或存在更有效判别方法时，仍然强制执行阶段结构 |
| 并行/子代理开发 | 当委派独立且边界明确的工作能提高速度或质量时才进行委派 | 不考虑任务耦合、风险或可用上下文，每项任务之后都启用新的实现代理和多个审查代理 |
| 请求/接收审查 | 对技术上实质性的批评进行验证，而不是表演式地接受意见 | 把强制审查节奏和语言规范当作流程合规要求 |
| 完成前验证 | 在宣称完成前要求新鲜证据 | 把验收简化为“在本条消息中”运行某条命令；Aimwright 验证的是用户的外层结果和实际交付状态 |
| `writing-skills` | 根据实际行为评估可复用的代理指导 | 将插件编写方法论作为面向最终用户的运行时工作流一并发布 |

这些是关于 GPT-5.6 潜在失败风险的设计假设，并非对 Superpowers 的实测定论。某种机制对其他模型、团队或风险偏好仍可能很有价值。因此，Aimwright 的发布评估同时包含裸 GPT-5.6 和固定版本的 Superpowers，而不是假设上述架构批评本身就能证明 Aimwright 更优。

## 先前 Superpowers Lite 原型带来的教训

保留的有用思路：

- 自适应执行深度；
- 只提出会实质影响结果的问题；
- 以证据为先的调试和最早偏差分析；
- 将诊断授权与修复授权分离；
- 按风险选择适当程度的审查与测试；
- 对照证据验证每项声明，并准确报告交付状态；
- 不自动创建 hook、worktree、提交或推送；
- 使用官方结构校验、隔离安装、mutation 检查和固定版本的研究来源。

Aimwright 不得重蹈的失败：

- 围绕四个宽泛的工作流技能预先固定架构；
- 没有真正能替代 Superpowers brainstorming 的目标收束机制；
- 验证范围仅限于代码变更，而不是用户的外层结果；
- 仅凭结构检查、一个 fixture 和叙述式场景审查就宣称 `v0.1.0`，与此同时，仓库自身的研究仍将净收益称为假设；
- 完全没有开展基础的裸 GPT-5.6 / Superpowers / 候选版本对比；
- 把成功安装或推送当作产品有效性的证明。

## Aimwright 的设计回应

Aimwright 使用三个边界明确的技能，而不是全局工作流：

- `shape-goal`：负责在实施前校正设计目标，并承接 Plan 模式的输出；
- `trace-failure`：仅在观察到失败后增加因果分析约束；
- `prove-outcome`：负责在目标层级完成验收。

中间的实现过程继续交由 GPT-5.6 自主判断。TDD、审查、子代理、持久化文档和发布操作都是根据任务选择的工具，而非强制阶段。

即使通过发布前冒烟评测，这一架构仍然只是假设。提示词长度、校验器通过、安装成功和主观上的优雅，都不能替代证明模型获得持久改进的证据。真正有用的信号最终必须来自实际编码工作，以及能够据此改进或删除指令的具体退化案例。

## 评估方案选择

OpenAI 当前的迁移指导推荐使用 Promptfoo，作为即将退役的 Evals 平台在本地、由代码管理的替代方案。Promptfoo 提供内置的 `openai:codex-sdk` 提供方，可以指定 Codex 模型、沙箱、工作目录和隔离的 `CODEX_HOME`，并记录启发式的技能读取证据。因此，Aimwright 直接使用该提供方，而不是维护自定义运行器、评分器、轨迹格式或统计系统。

`v0.1.0` 门槛让裸 GPT-5.6 Sol、固定版本的 Superpowers 和精确的 Aimwright 候选版本这三个对照组，分别在五个场景上各运行一次。对配对输出的检查只用于发现目标忠实度、因果推理、验收诚实性、过时计划适应能力和短任务比例原则方面的明显缺陷。Promptfoo 还会检查三个正向技能路由和清晰任务的负向边界。

来源：

- [OpenAI：从 OpenAI Evals 迁移到 Promptfoo](https://developers.openai.com/cookbook/examples/evaluation/moving-from-openai-evals-to-promptfoo)
- [OpenAI Codex 用例：使用 Promptfoo 评估 AI 应用](https://learn.chatgpt.com/use-cases/ai-app-evals)
- [Promptfoo OpenAI Codex SDK provider](https://www.promptfoo.dev/docs/providers/openai-codex-sdk/)
- [Promptfoo：测试 agent skills](https://www.promptfoo.dev/docs/guides/test-agent-skills/)

## 通过评估能够和不能证明什么

通过评估可以证明：精确的候选版本加载了预期技能，并且在这个小型、固定版本的冒烟评测中没有表现出阻碍发布的缺陷。它不能证明 Aimwright 胜过任一基线、能改善所有仓库或工作负载，也不能证明它在未来的模型或 Codex 构建版本上仍然有用。

发布声明必须保持在这一范围内。更广泛的信心应来自用户的实际工作，以及逐步积累的回归用例。若在真实任务中，Aimwright 导致了不必要的仪式、机械服从过时计划、薄弱的技术判断或虚假信心，这类证据比对这一小型发布前样本作有利解读更有力。
