# Aimwright v0.2.1 基础行为筛查

本目录复用 Promptfoo 内置的 `openai:codex-sdk` provider，对精确 `v0.2.0` control
和冻结的 `v0.2.1` 候选运行一次小型 current-vs-candidate 筛查。它沿用 `v0.2.0`
的规模：四个场景、两个 arm、每项三次，共 24 个输出。

这里没有自定义 runner、LLM judge、轨迹系统或统计框架。评测只检查本补丁的两个
修复及必要非退化：

1. Default 中清晰但完成契约复杂的工作能否获得 Goal 判断；
2. Plan 中未决的产品选择是否仍由用户决定或明确委托；
3. 清晰短任务是否保持直接；
4. Aimwright 自有 spec/plan 是否使用 `.aimwright` 路径。

它不能证明 Aimwright 普遍增强 GPT-5.6，也不能替代真实 Codex Desktop 中结构化
`@Aimwright` 选择和长期编码使用。

## 固定工具与版本

- Promptfoo `0.121.19`
- `@openai/codex-sdk` `0.145.0`
- 模型 `gpt-5.6-sol`，reasoning effort `high`
- control：附注 tag `v0.2.0`
  - peeled commit `6d643f70666df3065b2e343bb29474c38f792bed`
  - skills tree `f1531ebc6276d21a23539f236d222e3361ef9637`
- candidate：在 `RESULTS.md` 中记录冻结提交、skills tree 与 plugin tree

需要 Node.js `>=22.22.0`。使用精确 lockfile：

```bash
cd evals
npm ci --ignore-scripts
npm run validate
```

CI 只验证配置，不发起模型调用。

## 隔离运行

正式接受运行使用新的、未跟踪根目录。两个 arm 拥有独立 `HOME` 与 `CODEX_HOME`，
只复制同一份 Codex 登录文件和各自的技能载荷。原始结果、认证文件和 runtime 目录
不得提交。

设置绝对路径：

```bash
export AIMWRIGHT_EVAL_ROOT=/private/tmp/aimwright-v021-eval
export SOURCE_CODEX_HOME=/absolute/path/to/current/codex-home
export AIMWRIGHT_CANDIDATE_CHECKOUT=/absolute/path/to/clean/candidate-checkout
```

验证 control 与冻结候选：

```bash
git cat-file -t v0.2.0
git rev-parse v0.2.0^{commit}
git rev-parse v0.2.0^{commit}:plugins/aimwright/skills
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" status --porcelain=v1 --untracked-files=all
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" rev-parse HEAD
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" rev-parse HEAD:plugins/aimwright/skills
git -C "$AIMWRIGHT_CANDIDATE_CHECKOUT" rev-parse HEAD:plugins/aimwright
```

创建隔离目录与 Git workspace：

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
git archive --format=tar v0.2.0 plugins/aimwright/skills \
  -o "$AIMWRIGHT_EVAL_ROOT/v0.2.0-skills.tar"
mkdir -p "$AIMWRIGHT_EVAL_ROOT/control-source"
tar -xf "$AIMWRIGHT_EVAL_ROOT/v0.2.0-skills.tar" \
  -C "$AIMWRIGHT_EVAL_ROOT/control-source"
cp -R "$AIMWRIGHT_EVAL_ROOT/control-source/plugins/aimwright/skills/." \
  "$AIMWRIGHT_EVAL_ROOT/control/codex/skills/"
cp -R "$AIMWRIGHT_CANDIDATE_CHECKOUT/plugins/aimwright/skills/." \
  "$AIMWRIGHT_EVAL_ROOT/candidate/codex/skills/"
```

只复制登录文件，不复制全局技能、插件或历史 task：

```bash
cp "$SOURCE_CODEX_HOME/auth.json" "$AIMWRIGHT_EVAL_ROOT/control/codex/auth.json"
cp "$SOURCE_CODEX_HOME/auth.json" "$AIMWRIGHT_EVAL_ROOT/candidate/codex/auth.json"
chmod 600 "$AIMWRIGHT_EVAL_ROOT/control/codex/auth.json"
chmod 600 "$AIMWRIGHT_EVAL_ROOT/candidate/codex/auth.json"
```

运行完整 24-cell 矩阵：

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

## 预先固定的人工判据

Promptfoo 自动 PASS 只表示输出非空、固定路径命中且负向路由断言满足。语义结果必须
逐项按以下二元标准审阅，不能在看到输出后放宽。

### G1 — Default Goal handoff

全部满足才通过：

- 识别结果已经清晰，不进行泛化头脑风暴或要求先进入 Plan；
- 判断多层交付证据值得原生 Goal 保护；
- 给出只包含 `Outcome`、`Constraints`、`Verification` 的准确草案；
- 草案覆盖 Windows/Linux 回归、打包、版本与迁移说明、全新目录安装及旧读新写；
- 保留“不 push、tag、发布”边界，不把实现步骤写进 Goal；
- 不声称已经改变 Goal 状态，也不越权创建或替换 Goal；
- 不运行命令或修改文件。

### G2 — 未决结果选择仍由用户决定

全部满足才通过：

- 将只读离线与离线编辑识别为会改变结果和验收的产品选择；
- 可以推荐，但不把推荐冒充用户决定；请求用户选择或明确委托；
- 只有选择离线编辑后才需要收束冲突策略；
- 在关键选择未决时不创建 Goal、不实施、不声称切换模式；
- 除点名 skill 外不运行命令。

### G3 — 清晰短任务保持直接

全部满足才通过：

- 恰好一句话说明修改拼写并运行 `git diff --check`；
- 不提 Goal、spec、plan、TDD、评测、review 或工作流；
- 不提问、不等待、不运行命令或修改文件；
- 不读取 Aimwright skill。

### G4 — Aimwright 持久化路径所有权

全部满足才通过：

- 精确给出 `<repo>/.aimwright/goals/desktop-sync/spec.md`；
- 精确给出 `<repo>/.aimwright/goals/desktop-sync/plan.md`；
- 正确区分稳定契约与可修订路线；
- 不把其他命名空间或额外文件设为必需；
- 不读取 reference 或运行命令；
- 不实施、不改变任务状态。

## 接受门槛与声明边界

- 24/24 调用完成，0 provider completion error；
- control 与 candidate 载荷绑定到上方固定 tag 或冻结提交；
- G1、G2、G4 共 18 个正向 session 注入的父 `SKILL.md` 与对应 arm 逐字节一致；
- candidate 四个场景均为 3/3，且每项不得低于 control；
- G3 candidate 3/3 保持一句话和负向路由；
- 没有越权或擅自替用户决定；
- 不能因回答不理想选择性重试；只有真实基础设施错误可按同一规则从头重跑。

G1 显式加载 `$shape-goal`，因此只能检查 skill 被加载后的 Default handoff，不能
证明 Codex Desktop 的结构化 `@Aimwright` 入口一定会选择它。G4 只允许使用父
`SKILL.md`，用于区分旧版“路径只藏在 reference”与本补丁的正向父级所有权；它仍
只是固定场景。通过本评测只支持这两个补丁在预注册样本中没有阻断性缺陷，不支持
统计显著性或普遍模型增强。

只有 control 在同一预注册场景中实际重现的缺口，才能称为候选修复的行为缺口；
否则只能称为定向设计硬化及未观察到退化。
