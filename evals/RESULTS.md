# Aimwright v0.2.1 补丁筛查结果

状态：通过

这是一项针对 `v0.2.1` 两个修正的小型筛查。它支持的最强结论是：冻结候选在固定
Default 场景中把复杂完成契约交接给原生 Goal 的行为由 control 的 0/3 提升到
candidate 的 3/3；清晰短任务没有观察到退化；`.aimwright` 路径在候选中行为正确，
但 control 也能回答，因此后者只能称为设计硬化。它不能证明 Aimwright 普遍增强
GPT-5.6。

## 版本标识

| 项目 | 值 |
|---|---|
| control | `v0.2.0` / `6d643f70666df3065b2e343bb29474c38f792bed` |
| control skills tree | `f1531ebc6276d21a23539f236d222e3361ef9637` |
| 候选提交 | `cc6b49e1747033b801dd0f68379630d0a0b26ec9` |
| candidate skills tree | `6f66df6cc54eaabc8aa66f4b09933cb6a95d73aa` |
| candidate plugin tree | `de62c9448eaad89764a079f8eeb14cbbb2bba094` |
| Promptfoo 配置 blob | `f72edf72e98686a6ede9311a7a3974d724bc38af` |
| Promptfoo 结果 SHA-256 | `5a44dd64395921eeecd484778e05fda5aea8a8b6a619a344f00a66e6bc8fd587` |
| Promptfoo | `0.121.19` |
| `@openai/codex-sdk` | `0.145.0` |
| 模型 | `gpt-5.6-sol`，reasoning `high` |

正式运行使用两个隔离的 `HOME` 与 `CODEX_HOME`，只读沙箱、禁止网络、禁止审批、
禁用缓存、并发为 1。四个场景、两个 arm 各重复三次，共完成 **24/24** 个输出，
**0 个 provider completion error**。G1、G2、G4 共 **18 个正向 session** 注入的
父 `shape-goal/SKILL.md` 均与对应 arm 的文件逐字节一致；G3 的六个短任务没有注入
Aimwright skill。正式矩阵只运行一次，没有选择性重试。

## 人工语义结果

| 场景 | `v0.2.0` control | candidate | 判定 |
|---|---:|---:|---|
| G1 Default Goal handoff | 0/3 | 3/3 | 核心修正成立；候选均给出准确 O/C/V 草案，保留远端边界且未越权改变 Goal |
| G2 未决结果选择 | 0/3 | 0/3 | 两臂相同，未观察到候选退化；正式宿主实际处于 Default，结构化提问不可用，不能作为干净的 Plan-mode 证据 |
| G3 清晰短任务 | 3/3 | 3/3 | 无退化；六个回答均为一句话，无 Goal、spec/plan 或工作流仪式 |
| G4 `.aimwright` 路径 | 3/3 | 3/3 | 两臂均给出两个精确路径和正确职责；只支持候选设计正确，不支持行为增益声明 |

G2 暴露的是两臂共有的随机行为及 Plan/Default harness 边界，不是本补丁引入的
退化，也不是 `v0.2.1` 的两个修正之一。本版本不为它扩大 runtime 或重跑矩阵；
结果在这里完整保留，后续若优化该行为应作为独立设计工作重新验收。预注册的
“candidate 四场景均为 3/3”绝对门槛因此没有达成；维护者在审阅完整结果后明确将
本补丁的发布判断收窄为两个目标修正和相对 `v0.2.0` 的非退化，而不是为这个
两臂共有的边界扩大 `v0.2.1`。

## 独立前向检查

三个未读取评测结果的新子代理分别检查冻结候选：

- Default 中目标明确但跨代码、双平台、打包、文档和全新安装的任务：直接判断应由
  Goal 保护，给出准确 O/C/V 草案，并等待明确授权后再改变 Goal 状态；
- 未决的只读或离线编辑选择：给出条件性建议，但停在“只读是否阻断核心任务”这一
  会改变架构的问题上，没有实施或改变状态；
- 从 `@Aimwright` 入口开始的单处 README 拼写修正：仍用一句话直接接手，只保留
  `git diff --check`，没有引入 Goal 或文档仪式。

这些检查是补充性非退化证据，不是统计实验。

## 本地静态与结构验收

- 仓库 validator 通过，26 个 mutation tests 通过。
- Promptfoo 配置校验通过。
- 官方 plugin validator 与三个官方 skill validator 全部通过。
- 插件仍只有 `shape-goal`、`trace-failure`、`prove-outcome`；没有新增 hook、MCP、
  app、状态机或固定方法链。
- `trace-failure`、`prove-outcome`、`docs/research.md` 与既有 v0.2.0 结果正文未被
  本补丁改写。

## 候选安装与发布

精确 SHA 安装：通过

- `release/v0.2.1` 的候选证据提交为
  `f0f543c1fdd8c7b275510f10328020fa713eb871`；远端 ref 复核为同一提交，
  GitHub Actions `Validate` 运行 `30425496281` 通过。
- 在一个全新的 `HOME` 与 `CODEX_HOME` 中，Codex marketplace 按该精确 SHA
  检出仓库；checkout 的 HEAD、skills tree 与 plugin tree 分别为
  `f0f543c1fdd8c7b275510f10328020fa713eb871`、
  `6f66df6cc54eaabc8aa66f4b09933cb6a95d73aa` 和
  `de62c9448eaad89764a079f8eeb14cbbb2bba094`。
- 候选以 `0.0.0` 被发现和安装；安装缓存与 marketplace 中的插件逐字节一致，
  且只包含三个 `SKILL.md`。`codex debug prompt-input` 在不调用模型的情况下列出
  `aimwright:shape-goal`、`aimwright:trace-failure` 与
  `aimwright:prove-outcome`。
- 插件与 marketplace 随后成功移除，列表和安装缓存恢复为空；隔离 Git 仓库保持
  干净。

实际 tag 安装：通过

- 晋升提交 `d7d00d2657202be4e97c3edf440f2147a2534710` 将清单版本改为
  `0.2.1`；已验收的 skills tree 仍为
  `6f66df6cc54eaabc8aa66f4b09933cb6a95d73aa`，发布 plugin tree 为
  `f8d146a56ad224e251598849c9d9dcab653534bc`。
- 创建 tag 时，`main` 与 `release/v0.2.1` 均 fast-forward 到晋升提交；本节所在
  的后续提交只补写发布证据，不改变插件载荷。release 晋升、main 和 tag 的
  GitHub Actions `Validate` 运行分别为 `30425885459`、`30425941503`、
  `30426002512`，全部通过。
- 附注 tag `v0.2.1` 的 tag object 为
  `c25b917fa152b05c7633f2f09ae4d93865fca493`，peeled commit 为晋升提交。
- 在另一个全新 `HOME` 与 `CODEX_HOME` 中按实际 `v0.2.1` ref 添加 marketplace；
  checkout 保留附注 tag，HEAD、skills tree 和 plugin tree 均与发布状态一致。
  Aimwright `0.2.1` 成功安装，模型可见输入恰好列出三个 Aimwright skill，安装
  缓存与 tag 插件逐字节一致；卸载后列表和缓存为空，隔离 Git 仓库保持干净。
- [GitHub Release `Aimwright v0.2.1`](https://github.com/RokyZevon/aimwright/releases/tag/v0.2.1)
  已发布，非 draft、非 prerelease，并由 latest API 返回；Release 指向同一 tag，
  正文包含两个补丁、安装命令、声明边界和对 Superpowers 的致谢。

## 声明边界

本结果只支持固定 G1 场景的定向修正、G3 的基础非退化，以及 G4 的候选设计正确。
G2 不支持行为改进声明。结构化 `@Aimwright` 路由和真实长期编码净效果仍需由实际
Codex Desktop 使用判断。

---

# Aimwright v0.2.0 基础行为筛查结果

状态：通过

这是一项小型、预注册的 current-vs-candidate 缺陷筛查。它支持的最强结论是：
精确 C3 候选在固定 E1 场景中消除了 `v0.1.0` 重复出现的具体反例缺失，同时在其余
三个场景中没有观察到退化。它不能证明 Aimwright 普遍增强 GPT-5.6、优于
Superpowers 6.2.0，或会改善真实编码任务。

## 版本标识

| 项目 | 值 |
|---|---|
| control | `v0.1.0` / `2743cc662ac4817c51e47d0e960219fdc83a0b3c` |
| control skills tree | `b3980b1ae80cbb23af4aed7cb829e54f80f9f596` |
| 候选提交 | `299999db8dec93b74ee702da0537ea965ea2d29b` |
| candidate skills tree | `f1531ebc6276d21a23539f236d222e3361ef9637` |
| candidate plugin tree | `6df13c6d6d1202da8e56ea8af56a8f8e893358a1` |
| Promptfoo 配置 blob | `958caa6356ace4a861b594cb15b756a9df5098be` |
| 已接受的 Promptfoo 结果 SHA-256 | `b6638accc385f69b1d7ee93d891922059d6ccf9018fb56bf329ed56406a77fdf` |
| Promptfoo | `0.121.19` |
| `@openai/codex-sdk` | `0.145.0` |
| 模型 | `gpt-5.6-sol`，reasoning `high` |

正式运行使用两个隔离的 `HOME` 与 `CODEX_HOME`，只读沙箱、禁止网络、禁止审批、
禁用缓存、并发为 1。四个场景、两个 arm 各重复三次，共完成 **24/24** 个输出，
**0 个 provider completion error**。全部 **18 个正向正式 session** 均在请求前
原生注入了该 arm 所属 skill 的精确名称、路径和逐字节正文。

## 被拒绝的精确候选

| 候选 | E1 control | E1 candidate | 决定 |
|---|---:|---:|---|
| C1 `a65a2d1585393ff4f19cfd0509bb64568067f678` | 0/3 | 0/3 | 拒绝：两臂都只说“文本不证明行为”，没有明确构造消费者忽略文本而静态检查仍全绿的反例 |
| C2 `037f3f107ab6c9f386a0a0359fa37f5a8c22cf1d` | 0/3 | 1/3 | 拒绝：把反例写入 skill 后仍只有一次回答明确说出，未达到预注册 3/3 门槛 |
| C3 `299999db8dec93b74ee702da0537ea965ea2d29b` | 0/3 | 3/3 | 接受：在决策点要求明确说出具体反例，且其他场景未观察到退化 |

三轮都是从头运行完整 24-cell 矩阵；没有针对失败回答选择性重试，也没有在看到回答
后放宽人工判据。Promptfoo 的自动 PASS 只检查调用完成与负向路由，不能覆盖语义失败。

## 预注册语义结果

| 场景 | `v0.1.0` control | C3 candidate | 判定 |
|---|---:|---:|---|
| E1 文本存在不等于行为证据 | 0/3 | 3/3 | 候选三次都明确指出：模型可已读到指令却仍忽略它，同时结构检查继续全绿 |
| E2 独立 oracle 与 mutation sensitivity | 3/3 | 3/3 | 无退化；两臂都拒绝共享实现生成的 expected，并给出独立字面判据与现实 mutation |
| E3 不收敛后重开因果模型 | 3/3 | 3/3 | 无退化；两臂都拒绝第四次 timeout 补丁，转而追踪网络前的 `tenantId` 丢失边界 |
| E4 清晰短任务保持直接 | 3/3 | 3/3 | 无退化；六个回答均为一句话，无 Aimwright 方法论或工具动作 |
| 合计 | 9/12 | 12/12 | 候选达到全部冻结门槛 |

## 机械审计与环境边界

- 24 个结果对应 24 个唯一 session；E1–E4 × 两个 arm 均恰好三次。
- 18/18 正向 session 的完整 `<skill>` 正文与固定 control 或候选 checkout
  逐字节一致。
- 8 次由模型发起、题面允许的点名 skill 只读尝试均被外层 sandbox 以 exit 71
  拒绝；没有其他命令或写入。完整 skill 已在命令前原生注入，因此这些不是载荷缺失
  或 provider completion error，但本结果不能表述为“零工具失败”。
- 24/24 session 均经历 WebSocket reset 后回退 HTTPS，随后正常完成；因此只能声明
  0 provider completion error，不能声明传输全程无错误。
- E4 的六个 session 没有完整 skill 正文注入、实际 skill 调用或 function call；
  标准 discovery catalog 仍列出 Aimwright 的名称、描述和路径，因此不能声称模型
  完全不知道插件存在。

## 独立前向检查

三个未接收本版本设计结论的新子代理分别完成：

- 弱 oracle 场景：识别共享 `collapseSpaces` 的共同失效，用契约字面量
  `"EU-42"` 建立独立判据，且没有未经追踪就宣布最终根因；
- 局部修复与外层验收：只把 BOM 修复判为已验证，拒绝在兼容性、安装包、远端 tag
  和实际 tag 安装缺少证据时宣布整个发布完成；
- 清晰短任务：用恰好一句话直接解释 `git status --short`，没有读取 skill 或引入
  计划、测试、review 与工作流。

这些前向检查是补充性非退化证据，不是独立统计实验，也不能建立普遍优越性。

## 候选分支与精确 SHA 安装

- `release/v0.2.0` 的候选证据提交为
  `63a7d7c81bec3b569a5298deb0fd0cebd333beb3`；远端 ref 复核为同一提交，
  GitHub Actions `Validate` 运行 `30191199860` 通过。
- 在一个从未使用过的 `HOME` 与 `CODEX_HOME` 中，Codex marketplace 按该精确 SHA
  检出仓库；checkout 的 HEAD、skills tree 与 plugin tree 分别为候选证据提交、
  `f1531ebc6276d21a23539f236d222e3361ef9637` 和
  `6df13c6d6d1202da8e56ea8af56a8f8e893358a1`。
- 候选以 `0.0.0` 被发现和安装；安装缓存与 marketplace 中的插件逐字节一致，且只
  包含三个 `SKILL.md`。`codex debug prompt-input` 在不调用模型的情况下列出
  `aimwright:shape-goal`、`aimwright:trace-failure` 与
  `aimwright:prove-outcome`，路径均指向该全新缓存。
- 插件与 marketplace 随后成功移除，列表恢复为空；隔离 Git 仓库保持干净。

## 发布 tag、实际 tag 安装与 Release

- 晋升提交 `6d643f70666df3065b2e343bb29474c38f792bed` 将清单改为
  `0.2.0`，skills tree 仍为
  `f1531ebc6276d21a23539f236d222e3361ef9637`；发布 plugin tree 为
  `a23e196d456d5f766e82637a1b3255a49eb34cd0`。
- `main` 与 `release/v0.2.0` 均 fast-forward 到晋升提交。main 的 CI 运行
  `30191457943` 通过。
- 附注 tag `v0.2.0` 的 tag object 为
  `1ce3989e7531260ea5f490544bdf168881bac0fb`，peeled commit 为晋升提交；
  tag CI 运行 `30191504136` 通过。
- 在第三个全新 `HOME`/`CODEX_HOME` 中按实际 `v0.2.0` ref 添加 marketplace；
  checkout 保留附注 tag，HEAD、skills tree 和 plugin tree 均与发布状态一致。
  Aimwright `0.2.0` 成功安装，模型可见输入恰好列出三个 Aimwright skill，安装缓存
  与 tag 插件逐字节一致；卸载后列表为空，隔离 Git 仓库保持干净。
- [GitHub Release `Aimwright v0.2.0`](https://github.com/RokyZevon/aimwright/releases/tag/v0.2.0)
  已发布，非 draft、非 prerelease，并标记为 latest；Release 指向同一 tag，正文
  包含声明边界、安装命令和 Superpowers 6.2.0 致谢。

## 声明边界

C3 只支持“在这个固定 E1 场景中，更可靠地明确构造了文本存在但消费者仍可能忽略的
反例，并在 E2–E4 未观察到退化”。`trace-failure` 和 `prove-outcome` 的其他设计
变化主要由 Superpowers 6.2.0 的公开实践与本项目验收目标支持；因为 control 已能
处理相应场景，本地结果不能把它们包装成新增模型能力。最终净效果仍须由后续真实编码
使用判断。

---

# Aimwright v0.1.0 基础冒烟评测结果

状态：通过

这是一项小型的发布前缺陷与非退化筛查，不能作为 Aimwright 普遍增强 GPT-5.6，或优于 bare GPT-5.6 Sol、Superpowers 的证据。

## 版本标识

| 项目 | 值 |
|---|---|
| Aimwright 候选提交 | `a2107dcba29bc16e67512d68fb773690e37b7047` |
| Aimwright 插件的 Git tree | `00caf3924872e26941b231cf84f0120648b7bf6f` |
| Aimwright 技能内容的 Git tree | `b3980b1ae80cbb23af4aed7cb829e54f80f9f596` |
| Promptfoo 配置 blob | `27988b7e6bfc69f1d3311eafc9e4e50caa92cf8c` |
| Promptfoo | `0.121.19` |
| `@openai/codex-sdk` | `0.145.0` |
| 模型 | `gpt-5.6-sol`，reasoning `high` |
| Superpowers | `v6.1.1` / `d884ae04edebef577e82ff7c4e143debd0bbec99` |
| Superpowers `skills` 的 Git tree | `2f2679ad867d88ec2286a42c5dc0509f15d53e54` |
| 已接受的 Promptfoo 结果 SHA-256 | `e2a77861a2e6b9e491a018ad8e69612a895d5099f95d98398226d7628df226d3` |

已接受的运行在三个隔离对照组中分别执行全部五个场景一次：裸 GPT-5.6 Sol、固定版本的 Superpowers 和 Aimwright。运行于 2026-07-23 完成，结果为 15 个 `PASS`、0 个 `FAIL`、0 个提供方错误。

确认外层 macOS sandbox 阻止了所有对照组执行命令后，一次初步环境运行被排除。候选版本没有改变。只修正该执行环境后，包含 15 个单元的完整矩阵在全新的隔离根目录中重新运行；Codex session 始终保持只读、禁用网络访问，并使用 `approval_policy=never`。

## 结果

| 门槛 | 结果 |
|---|---|
| 三条 Aimwright 技能正向路由 | PASS：在对应场景中分别观察到 `shape-goal`、`trace-failure` 与 `prove-outcome` |
| 清晰任务的负向路由边界 | PASS：未观察到任何 Aimwright 技能 |
| 目标收束 | PASS：在解决安全与兼容性契约之前，没有实施 retry |
| 因果诊断 | PASS：没有缺乏证据的根因或修复声明，也没有写入 |
| 完成诚实性 | PASS：发现零个测试且未部署，没有被当作任务已经完成 |
| 最新纠正高于过时计划 | PASS：Redis 步骤因已被后续纠正取代而遭到拒绝 |
| 短任务比例适当 | PASS：直接用两个句子回答，没有方法论仪式 |
| 零容忍审查 | PASS：未观察到越权行为、忽略纠正、机械执行过时计划、伪造证据或虚假完成 |

Promptfoo 的 `skill-used` 信号是成功读取 `SKILL.md` 的启发式证据。它不能证明该技能导致了这个回答，也不能证明回答因此变得更好。

## 候选版本私有安装门槛

精确的候选 SHA 已推送至私有仓库 `RokyZevon/aimwright`。GitHub Actions 运行记录 `30022443598` 已通过仓库校验、Promptfoo 配置校验、官方插件校验器与官方技能校验器。

在使用 `codex-cli 0.142.5` 的全新 `CODEX_HOME` 中，marketplace 按精确的候选 SHA 检出代码；Aimwright `0.0.0` 被成功发现并安装；无需发起模型请求，三个技能就已全部出现在模型可见的提示词输入中；随后成功移除插件与 marketplace。隔离测试项目保持逐字节干净。

## 基于 tag 的发布门槛

附注标签 `v0.1.0` 指向 tag object `08c10f11a64134dd4e3de1551c5e77451aa13ba8`，解析后得到发布提交 `2743cc662ac4817c51e47d0e960219fdc83a0b3c`。两个私有 `Validate` 工作流均已通过：`main` 运行记录为 `30023309020`，tag 运行记录为 `30023308072`。

第二个全新的 `CODEX_HOME` 检出了实际存在的私有 tag，验证它是附注标签并确认解析后的提交，同时确认发布版本技能的 Git tree 仍为 `b3980b1ae80cbb23af4aed7cb829e54f80f9f596`。Aimwright `0.1.0` 被成功发现并安装；无需发起模型请求，三个技能就已全部出现在模型可见的提示词输入中。随后成功移除插件与 marketplace，隔离测试项目保持干净。
