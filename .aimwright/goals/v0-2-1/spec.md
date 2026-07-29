# Aimwright v0.2.1 规格

状态：补丁候选
基线：已发布的 `v0.2.0`
目标版本：`v0.2.1`

## 目标结果

以最小变更修复 `v0.2.0` 真实使用中暴露的两个设计失误，并将验收后的同一份源码
发布为可直接安装的 `v0.2.1`：

1. 用户在 Default 中选择 Aimwright 时，`shape-goal` 应主动判断清晰但完成契约复杂
   的工作是否值得使用原生 Goal，并形成准确的 Goal 契约；不得强制先经过 Plan 或
   泛化头脑风暴。
2. Aimwright 拥有的持久化 Goal 文档统一位于
   `<relevant-repo-root>/.aimwright/goals/<goal-slug>/`，其中 `spec.md` 保存稳定
   契约，`plan.md` 保存可修订路线。

## 稳定边界

- 保留 `shape-goal`、`trace-failure`、`prove-outcome` 三个技能。
- `trace-failure` 与 `prove-outcome` 的运行时载荷保持不变。
- 不新增 hook、MCP、app、技能、状态机、固定生命周期、强制 TDD 或 reviewer 流程。
- 只约束目标、授权、状态一致性和验收等不变量；执行路线继续由 GPT-5.6 自主决定。
- runtime skill 与 metadata 使用英文；`README.md` 使用英文，
  `README.zh.md` 使用中文。
- 不将小样本评测描述为普遍模型增强；真实净效果仍由后续编码使用判断。

## 验收

### A1 — 共性静态验收

- 仓库 validator、既有 mutation tests、Promptfoo 配置校验、官方 plugin validator
  和三个官方 skill validator 全部通过。
- 最终插件仍只有三个技能及既有 reference，没有被禁止的运行时机制。

### A2 — 基础行为筛查

- 只对冻结的最终候选运行一次与 `v0.2.0` 同量级的 Promptfoo 对照：
  四个场景、两个 arm、每项三次，共 24 个输出。
- 场景只覆盖本版 Goal handoff、未决产品选择、短任务非退化和 `.aimwright` 路径。
- 使用预先固定的二元语义判据，不选择性重试，不扩展为统计实验。

### A3 — 少量独立前向检查

- 使用约三个独立检查补充验证 Default Goal handoff、未决选择和短任务比例原则。
- 前向检查不替代 Promptfoo，也不构成普遍优越性证据。

### A4 — 精确候选与安装

- 验收期间 manifest 保持 `0.0.0`；提交并推送最终候选，确认远端 SHA 与 CI。
- 在全新 `HOME`/`CODEX_HOME` 中按精确 SHA 安装，核对版本、三个技能、逐字节载荷、
  完整卸载和隔离仓库无修改。

### A5 — 发布

- A1–A4 全部通过后才把 manifest 晋升为 `0.2.1`；已评测 skills tree 不变。
- 确认 `origin/main` 未漂移后 fast-forward main，创建附注 tag `v0.2.1` 和
  GitHub Release，并核对 main、tag、Release、提交与 CI 一致。
- 在另一个全新环境中按实际 tag 重做安装、发现、载荷和卸载验收。

## 非目标

- 为未来 `v0.3.0` 预先优化或重做整体提示词设计。
- 复制 Superpowers 的完整方法链或扩大 eval 设施。
- 重新证明未修改的 `trace-failure` 与 `prove-outcome`。
