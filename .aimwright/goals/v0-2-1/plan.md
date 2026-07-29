# Aimwright v0.2.1 计划

本文件是可修订的执行假设；相邻 `spec.md`、用户最新纠正、当前源码和新鲜证据高于
本计划。

## 当前事实

- `v0.2.0` 的用户反馈总体良好；本版本只修两个已确认问题。
- 先前候选相对基线增加约 1,500 行，已经被放弃，不作为继续迭代的基线。
- 当前干净候选从 `origin/main` 的已发布 `v0.2.0` 状态重新构建。
- manifest 在全部候选验收完成前保持 `0.0.0`。

## 当前路线

1. 只修改 `shape-goal`、既有 Goal bridge 和必要 metadata，使 Default Goal handoff
   可达且保持自适应。
2. 在父 skill 中正向声明 `.aimwright/goals/<goal-slug>/`，保留窄持久化触发条件。
3. 完成英文 runtime、英文 README 与中文 README 的一致性修正。
4. 审计相对 `origin/main` 的 diff，删除不能直接服务上述要求的改动。
5. 按 `spec.md` 的 A1–A5 完成一次冻结候选验收与发布。

## 重新规划触发条件

- 修改扩展到未报告问题、第四个技能或新的运行时机制。
- Goal handoff 变成固定步骤链，或所有长任务都被机械送入 Goal。
- 基础筛查低于 `v0.2.0` control、出现短任务仪式或路径所有权漂移。
- promotion 后 skills tree 改变，导致冻结候选的行为证据失效。
