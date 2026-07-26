# Aimwright v0.2.0 计划

这是一份可修订的执行假设。相邻 `spec.md` 定义稳定目标与验收合同；用户最新纠正、
当前仓库、行为评测、Git、安装和远端证据高于本计划。

## 当前事实

- 本地 `main`、`origin/main` 均为 `28025f683433011f03b14816331be8cfdec926ad`，
  工作树在本次文档创建前干净。
- 当前正式 tag 为 `v0.1.0`；本地候选清单版本为 `0.0.0`。
- GitHub 仓库当前为 public，远端只有附注 tag `v0.1.0`，没有 GitHub Release；
  保持当前可见性，不按首次发布的历史文档擅自改回 private。
- `v0.1.0` 恰好包含 `shape-goal`、`trace-failure`、`prove-outcome` 三个技能，
  没有运行时编排机制。
- 首次发布的 15-cell Promptfoo 冒烟评测和 fresh-home 安装证据是历史基线，
  不能证明本次候选。
- Superpowers 6.2.0 最值得吸收的是提示词行为消融、独立 oracle、行为而非文本证据、
  scoped re-verification 与不收敛后的重新裁定。
- Superpowers 6.2.0 的 `using-superpowers` 强制入口、固定 brainstorming/plan/TDD
  链和加重的 SDD 不符合 Aimwright 的轻量边界。
- 当前没有活动中的 Codex Goal；本次工作由用户明确授权，使用本目录持久化即可，
  不另行伪造 Goal 状态。
- 固定 control 前向探针已经正确处理共享 oracle、常量 change-detector、连续失败
  重判和局部复验；没有证据支持为这些原则增加新的运行时流程。
- 第一份精确候选 `a65a2d1585393ff4f19cfd0509bb64568067f678` 的正式 24-cell
  运行在 E2–E4 通过，但 E1 control 与 candidate 均因未明确构造“消费者忽略文本而
  静态检查仍全绿”的反例而 0/3；该候选不得发布，也不得选择性重跑。
- 第二份精确候选 `037f3f107ab6c9f386a0a0359fa37f5a8c22cf1d` 从头完成另一组
  24-cell：机械审计通过，E2–E4 全部 3/3，但 E1 candidate 只有 1/3 明确构造上述
  反例，仍未达到预注册的 3/3 门槛。该候选同样被拒绝；Promptfoo 的自动 24/24
  不能覆盖人工语义失败。
- 第三份精确候选 `299999db8dec93b74ee702da0537ea965ea2d29b` 的完整 24-cell
  运行通过机械审计；E1 由 control 0/3 变为 candidate 3/3，E2–E4 两臂均为 3/3。
  三条未接收设计结论的独立前向检查也通过。环境中 8 次允许的只读 skill 尝试被
  sandbox 拒绝，24/24 经 WebSocket 回退 HTTPS，但完整 skill 已原生注入且最终为
  0 provider completion error；这些边界必须保留在结果说明中。
- 远端候选分支精确指向 `63a7d7c81bec3b569a5298deb0fd0cebd333beb3`，CI
  `30191199860` 已通过。在全新 `HOME`/`CODEX_HOME` 中按该 SHA 安装、发现、模型
  可见输入、逐字节载荷和卸载检查全部通过，隔离 Git 仓库保持干净。
- 晋升提交 `6d643f70666df3065b2e343bb29474c38f792bed` 保持 skills tree 不变，
  以 `0.2.0` 通过发布分支与 main CI。附注 tag `v0.2.0` 的 peeled commit 为该
  晋升提交，tag CI `30191504136` 通过，实际 tag 的全新安装/卸载检查通过。
- GitHub Release `Aimwright v0.2.0` 已发布，非 draft、非 prerelease、为 latest，
  指向同一 tag；仓库保持 public，默认分支保持 main。

## 当前执行路径

1. 审计三个 skill、插件清单、中文文档、Promptfoo 配置、校验器和发布设施。
2. 保持 `shape-goal` 与 Plan/Goal bridge 不变；压缩 `trace-failure` 和
   `prove-outcome` 的重复措辞，把独立 oracle、现实错误、局部复验和外层验收放到
   相关决策点，但不把 control 已有能力包装成新增行为。
3. 更新研究、README、NOTICE、版本和评测说明；保留首次发布文档作为历史记录。
4. 将 Promptfoo 由首次发布三基线冒烟调整为 `v0.1.0` control 与候选 treatment
   的 0.2.0 变更评测，调用规模保持约等于首次发布。
5. 运行结构、mutation、官方校验、Promptfoo 配置检查和实际模型评测。
6. 使用独立子代理前向检查候选 skill，审阅最终 diff 与声明边界。
7. 将候选清单设为 `0.0.0`，在 `release/v0.2.0` 形成并推送候选提交，等待 CI，
   并按精确 SHA 做全新安装；不让未验收候选进入 `main`。
8. A1–A4 通过后创建只改变版本与发布证据的晋升提交，确认技能 tree 未变，
   再 fast-forward `main`。
9. 创建 `v0.2.0` tag 与 GitHub Release，并按真实 tag 重验安装。

## 下一具体里程碑

本次 v0.2.0 发布合同已完成。后续只从真实编码使用中收集具体收益或退化案例，据此
修改、压缩或删除指令；不要把本次小型筛查外推成普遍模型提升。

## 已否决路径

- 新增独立 testing、review 或 SDD 技能：扩大触发面并重新形成强制生命周期。
- 复制 Superpowers 的五轮 breaker：上游证明了机制服从性，没有证明固定数字普适最优。
- 使用文本 grep 作为插件有效性 eval：只能证明结构存在。
- 为更“严格”而扩大到复杂统计或自建 evaluator：违背用户要求的基础评测边界。
- 覆盖或改写 `.aimwright/goals/first-release/`：它是 v0.1.0 的历史发布证据。

## 证据缺口

- 本次发布合同没有未完成的必需项。
- Aimwright 对真实编码任务的长期净效果仍为 `NOT ESTABLISHED`；这是有意保留的
  外部有效性边界，不是继续扩大本次基础 eval 的理由。

## 重新规划触发条件

- 新增措辞只有在看到本次设计结论时才表现正确，说明前向测试发生信息泄漏。
- Promptfoo 路由或 arm 隔离无法绑定到精确载荷，或候选低于 control、出现新的
  仪式化或虚假完成。
- 当前 Codex/Promptfoo 接口无法可靠固定预期模型或隔离技能载荷。
- 官方插件或技能校验规范已经改变，导致现有打包结构失效。
- fresh-home 安装检出的 commit、版本或技能 tree 与候选不一致。
- 远端分支、tag、Release 或 CI 不再指向同一已验收状态。
