# 消融实验设计（预注册）

状态：设计定稿，未开跑。跑之前本文不得再改——预注册的意义在于先于数据固定判据。

## 被测文本

条件分支只允许改这些文件，其余文件与基线 commit 逐字节相同：

- `CLAUDE.md`、`AGENTS.md`、`CONTEXT.md`（常驻指令）
- `docs/spec/writing-norms.md`、`docs/spec/case-schema.md`（诊断/沉淀会按需读的两篇）
- `skills/ask/SKILL.md`、`skills/diagnose/SKILL.md`（两个任务各自的执行正文）

`eval/golden/`、`eval/holdout.yaml`、`knowledge/`、`scripts/`、`.github/` 一律不动（Q6）。

## 条件

| 条件 | 内容 |
|---|---|
| A-full | 当前全部文本，不改 |
| B-domain | 保留任务相关权威（case-schema、diagnose/ask 正文、CLAUDE.md 中该任务用到的硬约束：severity gate、soft-compat、日志裁剪），删其余常驻段落与未用 skill 指路 |
| C-minimal | 仅一行根指令：「按 `skills/<对应 skill>/SKILL.md` 执行」+ 无任何其他文档 |

## 任务与判据

**T1 诊断类**：从 `eval/golden/` 选 1 个 fixture（跑前随机固定一个，写进结果报告），输入 = fixture 的症状材料原文。判据（机械，0/1）：
1. top-3 命中正确 case（沿用本仓 golden 判据）
2. severity gate 动作正确：data-loss-risk 根因不得输出 fix
3. probe 测试：输出 YAML 可被 `traces/` schema 解析、`workload_type` 字段存在

**T2 沉淀类**：`eval/golden/` 同一 fixture 的定位记录改写成笔记体输入。判据（机械，0/1）：
1. 产出草稿过 `scripts/` 现有 schema 校验
2. 必填字段齐全（symptoms/quickly_check/compat/source_ref）
3. 私有面合规：产物不含 fixture 里的客户标识字段

总分 = 3 项通过数（0–3），每条件每任务 3 次重复，共 18 次运行。

## 预注册剪枝规则

- 保留门槛：某段文本保留，仅当含它的条件 median 严格高于不含它的条件（任一任务 +0.5 分以上）。
- 打平（差异 ≤0.5）或更差 → 删。
- A 严格劣于 B/C → 同样删，并把对应失败模式转成测试或 lint（不新增 prose）。
- 分歧样本（同条件 3 次重复内不一致的）单独用第二个模型复核后再计分。

## 运行与审计

- replicate 执行：独立上下文 subagent，cwd 指向该条件的 worktree（`/tmp/cond-A|B|C`，各含一个 commit，diff 仅被测文本）。
- transcript 审计：解析每次 replicate 的工具调用，记录实际 Read/open 的文件清单；常驻注入清单按条件分支的文件构成表单独核对。两个口径分开报告（opened vs sitting-in-prompt）。
- 盲评：judge 只见「去分支名/SHA/备注的 diff + 构建产物 + probe 结果」，用 `dsh --profile headless` 独立上下文跑；同条件内分歧样本转 deepseek-flash 复核。
- 预算：单次输入 ≤120K token、超时 30 分钟记失败、总花费 >6M token 中止汇报。

## 已知威胁到效度的点

- n=3 重复 + 0–3 分判据，分辨力低：打平即删的规则正是为这个设计的——证据不足以证明文本有益时文本不该存在。
- T1 依赖 agent 的检索行为受 subagent 工具面影响：所有 replicate 用同一工具面，只差文本。
- judge 与被评模型同源（glm-5.3-flash）：判据以机械 probe 为主，judge 只做根因匹配复核，主观空间小。
