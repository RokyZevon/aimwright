# 研究依据

研究快照：2026-07-26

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
- [Superpowers v6.2.0 release](https://github.com/obra/superpowers/releases/tag/v6.2.0)
- [Superpowers v6.1.1…v6.2.0 compare](https://github.com/obra/superpowers/compare/v6.1.1...v6.2.0)

## Superpowers 做对了什么

当前研究基线是 obra/superpowers v6.2.0，提交为
`3dcbd5c4b48e02263fbf4a3c01e3fe4f81d584d9`。

这是本研究快照时间点的最新上游发布版本，并非为了便于批评而选择的旧版本。
Superpowers 6.1.0 已压缩始终加载的引导指令并移除 Codex session-start hook；
6.1.1 修复了 Codex 打包问题；6.2.0 又系统删除普通技能中的 recap、社会证明和重复
劝服，并用压力场景检查哪些解释真正影响行为。这些改动与 Aimwright 的方向一致；
但 `using-superpowers` 的强制入口和主要工作流门槛仍然存在。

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

### Superpowers 6.2.0 的具体启发与边界

对 `v6.1.1...v6.2.0` 的实际差异审计显示，普通技能确实变短，但不能把 6.2.0
称为整体轻量化：全部 `SKILL.md` 行数约减少 4.1%，词数却约增加 2.7%；排除
`subagent-driven-development` 后词数约减少 3.15%，而 SDD 自身增长约 32.1%。
其最核心的 `using-superpowers/SKILL.md` 逐字节未变，1% 触发、流程技能优先和
简单任务也不得视为过重等规则继续存在。

本版本重点吸收四类公开实践：

- **提示词行为消融**：删除 TDD 解释后，压力样本中的 test-first 遵从从 `8/10`
  降至 `5/10`。上游没有恢复整段说明，而是只把真正承重的反驳放到模型产生绕过理由
  的决策点。这说明提示词精简必须由行为证据决定，而不是由字数决定。
- **行为导向测试**：新的 `writing-good-tests` 要求每个测试说明它能捕获的现实破坏，
  期望值独立于被测实现，脚本按输入/输出/副作用测试，skill 与 prompt 按模型行为而非
  文本 grep 测试，并用现实 mutation 检查判据是否敏感。
- **结构化身份**：plan-scoped SDD workspace 减少文件覆盖、归属歧义和 Git 污染。
  上游评测也诚实记录：预期的 stale-ledger 推理错误在 25/25 baseline 中没有重现，
  原始 tool-call 数也未改善。Aimwright 已用 `.aimwright/goals/<slug>/spec.md` 与
  `plan.md` 表达持久文档身份，因此不复制 ledger。
- **有界修复复验**：恢复原 implementer、scoped re-review、最终外层 review 和
  circuit breaker 为不收敛循环提供了更明确的停止条件。Aimwright 只保留
  “局部修复证据不能替代外层验收；反复不收敛时重新检查目标、因果模型或判据”的原则，
  不复制固定五轮、角色状态机或模型升级策略。

来源：

- [TDD 压缩与退化实验](https://github.com/obra/superpowers/commit/b9e75dddec7a384f42ce08532ec17bb1ef5d9459)
- [Superpowers 6.2.0 writing-good-tests](https://github.com/obra/superpowers/blob/v6.2.0/skills/test-driven-development/writing-good-tests.md)
- [plan-scoped workspace 评测结果](https://github.com/obra/superpowers/blob/v6.2.0/docs/superpowers/specs/2026-07-06-sdd-plan-scoped-workspace-eval-results.md)
- [SDD fix-loop 设计](https://github.com/obra/superpowers/blob/v6.2.0/docs/superpowers/specs/2026-07-15-sdd-fix-loop-redesign-design.md)
- [独立 fix-loop 复验](https://github.com/prime-radiant-inc/superpowers-evals/blob/58aaf6d118e4249eb0c9803e9f9d7df133b7639a/docs/experiments/2026-07-17-pr1998-fix-loop-validation.md)

### 逐项技能取舍

固定版本的 Superpowers 语料包含 14 个 `SKILL.md` 文件，约 19,000 个英文单词。
这只是源文件规模对比，并不声称每一轮都会注入全部内容。Aimwright 的三个运行时
技能合计约 1,600 个英文单词。设计决策并不是“越短就必然越好”，而是优先保留已
观察缺口所需要的干预；对上游证据和本项目验收目标支持、但本地 control 已经做对的
决策点硬化，只能作为未证明增量收益的设计约束，并要求整体载荷下降与非退化结果。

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

这些是关于 GPT-5.6 潜在失败风险的设计假设，并非对 Superpowers 的实测定论。某种
机制对其他模型、团队或风险偏好仍可能很有价值。Aimwright `v0.1.0` 的发布筛查曾
同时包含裸 GPT-5.6 和固定版本的 Superpowers；`v0.2.0` 则只比较精确 `v0.1.0`
与候选。两者都不能让上述架构批评自动成为优越性证据。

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

OpenAI 当前的迁移指导推荐使用 Promptfoo，作为即将退役的 Evals 平台在本地、由代码
管理的替代方案。Promptfoo 提供内置的 `openai:codex-sdk` 提供方，可以指定 Codex
模型、沙箱、工作目录和隔离的 `CODEX_HOME`。Codex SDK 会原生注入被点名的 skill；
Promptfoo 0.121.19 的正向 `skill-used` 启发式不能识别这种注入，因此本版本从正式
session 绑定精确载荷，而不是为此编写自定义 runner 或 grader。

`v0.1.0` 门槛让裸 GPT-5.6 Sol、固定版本的 Superpowers 和精确 Aimwright 候选
分别在五个场景上运行一次。`v0.2.0` 改为更窄的 current-vs-candidate 消融：
精确 `v0.1.0` control 与候选在文本存在、独立 oracle、失败修复重判和短任务比例
四个压力场景上各运行三次，共 24 个输出。Promptfoo 只检查非空与技能路由；预注册
的二元语义标准由人工逐项审阅，不增加自建 runner 或未经人类标定的 LLM judge。

只有 control 上实际重现的缺口才允许宣称新增运行时约束修复了行为。预发布探针中，
`v0.1.0` 已正确处理共享 oracle、常量 change-detector、连续失败重判和局部复验。
第一份正式候选进一步暴露出一个更窄的 E1 缺口：control 和候选都没有明确说明
“消费者可能忽略已存在的指令，而静态检查仍全绿”，因此被拒绝。第二份候选把反例
写入 `prove-outcome` 后仍只有 1/3 回答明确说出，也被拒绝。第三份候选在相同决策点
要求明确陈述该具体错误状态，从头运行后由 control 的 0/3 变为 candidate 的 3/3，
而另外三个场景未观察到退化。这个结果只支持 E1 固定场景的定向修正；压缩数字只证明
提示载荷减少，不能证明普遍模型提升。

来源：

- [OpenAI：从 OpenAI Evals 迁移到 Promptfoo](https://developers.openai.com/cookbook/examples/evaluation/moving-from-openai-evals-to-promptfoo)
- [OpenAI Codex 用例：使用 Promptfoo 评估 AI 应用](https://learn.chatgpt.com/use-cases/ai-app-evals)
- [Promptfoo OpenAI Codex SDK provider](https://www.promptfoo.dev/docs/providers/openai-codex-sdk/)
- [Promptfoo：测试 agent skills](https://www.promptfoo.dev/docs/guides/test-agent-skills/)

## 通过评估能够和不能证明什么

通过评估可以证明：精确的候选版本加载了预期技能，并且在这个小型、固定版本的冒烟评测中没有表现出阻碍发布的缺陷。它不能证明 Aimwright 胜过任一基线、能改善所有仓库或工作负载，也不能证明它在未来的模型或 Codex 构建版本上仍然有用。

发布声明必须保持在这一范围内。更广泛的信心应来自用户的实际工作，以及逐步积累的回归用例。若在真实任务中，Aimwright 导致了不必要的仪式、机械服从过时计划、薄弱的技术判断或虚假信心，这类证据比对这一小型发布前样本作有利解读更有力。
