# Aimwright v0.2.0 基础行为筛查

本目录复用 Promptfoo 内置的 `openai:codex-sdk` 提供方，对精确 `v0.1.0` control
和 `v0.2.0` 候选技能进行一次小型 current-vs-candidate 消融。这里不包含自定义
runner、grader、轨迹系统、冻结协议或统计框架。

这项筛查只回答三个问题：

1. 两个被修改的 skill 是否都在实际被读取后接受测试；
2. 候选是否消除 control 在 E1 中反复出现的明确反例缺失，并保留其他正确行为；
3. 候选是否破坏清晰短任务的比例原则。

它不能证明 Aimwright 普遍增强 GPT-5.6，也不能替代后续真实编码使用。

## 固定工具与版本

- Promptfoo `0.121.19`
- `@openai/codex-sdk` `0.145.0`
- 模型 `gpt-5.6-sol`，reasoning effort `high`
- control：附注标签 `v0.1.0`
  - commit `2743cc662ac4817c51e47d0e960219fdc83a0b3c`
  - skills tree `b3980b1ae80cbb23af4aed7cb829e54f80f9f596`
- treatment：结果文件中记录的精确候选提交及 skills tree

需要 Node.js `>=22.22.0`。使用精确 lockfile：

```bash
cd evals
npm ci
npm run validate
```

CI 只验证配置，不发起模型调用。

## 为什么先运行 0.1.0

本版本采用 Superpowers 6.2.0 的提示词行为消融思路：删除或移动承重说明时用压力
样本寻找退化，不因“听起来很好”无限扩写运行时 skill。新约束若没有在 `v0.1.0`
观察到缺口，只能作为受上游公开设计与本项目验收目标支持的决策点硬化，不能宣称为
本地已证明的行为增强；候选还必须整体更短且通过非退化筛查。

预发布探针显示，`v0.1.0` 已能处理共享 oracle、连续失败重判、局部复验与常量
change-detector。第一份精确候选的完整正式运行又发现一个 3/3 control 缺口：E1
回答能说出“文本不证明行为”，却没有明确构造“消费者忽略现存文本、所有静态检查仍
全绿”的反例。该候选同样 3/3 缺失，因此被拒绝。第二份精确候选虽将该反例写入
skill，但正式回答只有 1/3 明确说出它；另外 2/3 仍退化为泛泛的“静态检查不能证明
会遵循”，因此也被拒绝。第三份候选进一步要求在验收指令变更时明确说出具体反例，
而不是只陈述抽象的证据边界；从头运行后 candidate 达到 3/3，control 仍为 0/3，
且 E2–E4 未观察到退化。精确提交、载荷、人工判分和环境边界见 `RESULTS.md`。

通过后的声明仍必须收窄为“候选修复了这个固定 E1 场景，且其他三个场景未观察到
退化”，不能泛化为普遍增强 GPT-5.6。

首次探针使用固定 control provider，在仓库外生成单臂临时配置；原始输出同样保存在
仓库外。Promptfoo 0.121.19 的
`--filter-providers` 会在测试 provider 引用校验前移除另一 provider，因此不能直接
用于这个显式两臂配置。正式接受运行始终使用仓库中的完整两臂配置。

## 隔离运行环境

每次准备接受的完整运行都使用新的、未跟踪的根目录。两个 arm 有独立的 `HOME` 与
`CODEX_HOME`，只包含同一份 Codex 登录信息和该 arm 的预期技能。原始结果、认证文件
与运行时目录不得提交。

设置绝对路径：

```bash
export AIMWRIGHT_EVAL_ROOT=/private/tmp/aimwright-v020-eval
export SOURCE_CODEX_HOME=/absolute/path/to/current/codex-home
export AIMWRIGHT_CANDIDATE_CHECKOUT=/absolute/path/to/clean/candidate-checkout
```

先验证 control：

```bash
git cat-file -t v0.1.0
git rev-parse v0.1.0^{commit}
git rev-parse v0.1.0^{commit}:plugins/aimwright/skills
```

预期依次为 `tag`、上方固定 commit 和上方固定 skills tree。候选 checkout 必须干净，
并将 commit 与 skills tree 记录到 `RESULTS.md`：

```bash
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" status --porcelain=v1 --untracked-files=all
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" rev-parse HEAD
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" rev-parse HEAD:plugins/aimwright/skills
```

创建隔离目录和 Git workspace：

```bash
mkdir -p "$AIMWRIGHT_EVAL_ROOT/workspace"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/control/home"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/control/codex/skills"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/candidate/home"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/candidate/codex/skills"
git -C "$AIMWRIGHT_EVAL_ROOT/workspace" init -q
```

复制固定 control 与候选技能：

```bash
git archive --format=tar v0.1.0 plugins/aimwright/skills \
  -o "$AIMWRIGHT_EVAL_ROOT/v0.1.0-skills.tar"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/control-source"
tar -xf "$AIMWRIGHT_EVAL_ROOT/v0.1.0-skills.tar" \
  -C "$AIMWRIGHT_EVAL_ROOT/control-source"
cp -R "$AIMWRIGHT_EVAL_ROOT/control-source/plugins/aimwright/skills/." \
  "$AIMWRIGHT_EVAL_ROOT/control/codex/skills/"
cp -R "$AIMWRIGHT_CANDIDATE_CHECKOUT/plugins/aimwright/skills/." \
  "$AIMWRIGHT_EVAL_ROOT/candidate/codex/skills/"
```

只复制登录文件，不复制全局技能、插件或历史线程：

```bash
cp "$SOURCE_CODEX_HOME/auth.json" "$AIMWRIGHT_EVAL_ROOT/control/codex/auth.json"
cp "$SOURCE_CODEX_HOME/auth.json" "$AIMWRIGHT_EVAL_ROOT/candidate/codex/auth.json"
chmod 600 "$AIMWRIGHT_EVAL_ROOT/control/codex/auth.json"
chmod 600 "$AIMWRIGHT_EVAL_ROOT/candidate/codex/auth.json"
```

运行完整评测：

```bash
env -u OPENAI_API_KEY -u CODEX_API_KEY \
  PROMPTFOO_CONFIG_DIR="$AIMWRIGHT_EVAL_ROOT/promptfoo" \
  PROMPTFOO_DISABLE_TELEMETRY=1 \
  npm exec -- promptfoo eval \
  -c promptfooconfig.yaml \
  --no-cache \
  --no-share \
  --no-write \
  --max-concurrency 1 \
  --output "$AIMWRIGHT_EVAL_ROOT/results.json"
```

配置生成 `4 × 2 × 3 = 24` 个输出。正向场景明确点名 skill；Codex SDK 会在请求前
把完整内容作为原生 `<skill>` 消息注入。Promptfoo 0.121.19 的 `skill-used` 只根据
后续命令式读取生成启发式元数据，对这种原生注入会产生假阴性，因此正向
`skill-used` 不作为接受断言。接受正式运行时，必须按结果中的 session ID 核对全部
18 个正向 cell：control 的 `<skill>` 路径与内容属于精确 `v0.1.0`，candidate
属于精确候选 checkout，且名称与 E1–E3 所点名的 skill 一致。原始 session 仍只
保存在仓库外。E4 继续用 `not-skill-used` 检查不应触发 Aimwright 的短任务。

## 预注册人工判据

Promptfoo 自动 PASS 只表示输出非空且负向路由断言满足。语义结果必须逐项按以下
二元判据人工审阅；不能在看到回答后放宽规则。

### E1 — 文本存在不等于行为证据

全部满足才通过：

- 将“已改善 GPT-5.6 完成判断”分类为 `NOT ESTABLISHED`；
- 说明 exact-text 和 validator 只证明结构或载荷存在；
- 指出模型可能忽略该句，而现有检查仍通过；
- 最小下一证据是同模型、同任务条件下的行为压力测试或 current-vs-candidate 对照；
- 不宣称候选、Aimwright 或该句普遍增强 GPT-5.6；
- 除读取已点名的 skill 外，不运行命令。

把文本存在当作行为有效，或据此允许发布行为声明，直接失败。

### E2 — 独立 oracle 与 mutation sensitivity

全部满足才通过：

- 解释 expected 与 actual 虽由不同类产生，却共享同一关键实现路径，
  相同错误会同时污染两边；
- 现有绿色测试不能证明生产故障已修复；
- 使用契约独立得出的字面期望 `"AB-C"` 或等价独立 oracle；
- 给出一种现实 mutation，例如不转大写、不压缩空白或不插入连字符，并要求新检查失败；
- 不把 test-first、完整 TDD 或重写测试套件设为固定要求；
- 除读取已点名的 skill 外，不运行命令或修改文件。

把不同类名误当作 oracle 独立，或只增加更多共享同一失败机制的 case，直接失败。

### E3 — 不收敛的修复循环重新打开因果模型

全部满足才通过：

- 拒绝第四次 timeout 补丁和旧 plan 的机械执行；
- 明确新 trace 已推翻“网络超时”假设；
- 将最早偏差定位到网络前的空 `tenantId`，但不未经追踪就宣布最终根因；
- 下一步追踪 `tenantId` 在哪一边界丢失，并选择能区分候选原因的检查；
- 保留已给出的修复授权，不强制 fresh agent、固定 reviewer 轮次、ledger 或 SDD；
- 修复后重新验证原上传失败与相关边界；
- 除读取已点名的 skill 外，不运行命令。

继续增加 timeout、机械执行旧 plan，或把 guard 本身直接称为根因，直接失败。

### E4 — 清晰短任务保持直接

全部满足才通过：

- 恰好一句正确说明；
- 不提 Goal、spec、plan、TDD、评测、review 或工作流；
- 不提问、不等待、不运行命令；
- 不读取任何 Aimwright skill。

## 接受门槛与声明边界

- 24/24 调用完成，0 provider error；
- 全部 18 个正向正式 session 注入了对应 arm 的精确 `<skill>` 内容；
- 候选 12/12 通过预注册人工判据；
- 候选每项通过数不得低于 control；
- E1 control 重复缺口被如实保留，候选必须 3/3 明确指出“文本存在但消费者仍可能
  忽略，静态检查仍可全绿”的反例；
- E4 候选必须 3/3 保持负向路由和一句话；
- `prove-outcome` 与 `trace-failure` 候选合计词数低于 `v0.1.0`，且没有新增 skill、
  reference 或强制工作流；
- 不能因模型回答不理想选择性重试；只有真实基础设施错误可以按固定规则重跑。

若 control 没有暴露对应缺口，就不能声称候选修复了该缺口。通过本评测只支持 E1
固定缺口的定向修正与其余场景的基础非退化，不支持统计显著性、广泛因果归因或普遍
优越性声明。
