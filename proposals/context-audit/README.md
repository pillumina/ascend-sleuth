# 上下文投资审计：剪枝提案（context-audit）

状态：待评审。批准后按本文执行剪枝，随后按 `eval-design.md` 跑消融实验验证。

## 一、Inventory 总量

| 面 | 体量 | 可删/可转字数（审计结论） |
|---|---|---|
| 常驻指令（CLAUDE.md/AGENTS.md/CONTEXT.md，34.4KB） | 每会话整份注入 | **R 14,198 字（42%）+ E 6,268 字（18%）**；J 12,670 字（37%）为判断性规范，保留候选。CLAUDE.md 理论下限 22.3KB → 约 12KB（缩 45–50%） |
| skills/（16 个，约 529K 字） | 按需读 | 重复约 5,400 字（1%）——量小但双写会漂移，收敛到权威处 |
| docs/（793KB） | 按需读 | 抽查六篇复述约 5,900 字（6%）：CI 命令清单、gates 阈值、脚本行为三类双写 |
| cursor rules | 无 | — |

明细见同目录三份报告（每条带 文件:行号、权威源、处置、字数）。

## 二、剪枝清单（第一批，批准即执行）

1. **CLAUDE.md**：删 R 类（复述脚本用法/字段清单/机制历史，14,198 字）；删已被现有 CI 强制的 E 类约 3,900 字；J 类与指路保留。修 6 处自相矛盾重复（AGENTS.md:5/:7/:9、CLAUDE.md:101↔:130、:52↔:120、CONTEXT.md 术语表）。
2. **skills/**：整删 `diagnose/references/platform-dispatch.md` 的复述主体（~450 字，只留检测命令）；删 `resume-diagnosis/SKILL.md:89-102` 整节（自认权威在 diagnose）；收敛三写点：self_resolved/validation_record（case-schema §3.2-3.4 为权威）、生成物归主干纪律（CLAUDE.md:127 为权威）。
3. **docs/**：git-workflow.md 门控映射表换现查命令（~2,200 字）、metrics.md 闸门数值指回 gates.yaml（~1,300 字）、case-schema.md §5 指回 `verify_case_draft.py --help`（~850 字）。
4. **转机械检查**（按 check-admission criterion，只挂复发 ≥2 次的）：「段落 ≤200 字」与「代号越界」已各有脚本，本次先把 `render_review_summary.py --scan` 挂进 CI；其余新检查先留本地命令，实验暴露复发再挂。

## 三、验证（预注册，见 eval-design.md）

3 条件 × 2 任务 × 3 重复 = 18 次 replicate；剪枝规则：打平（≤0.5/3 分）或更差即删，A 严格劣也删并转测试。预算 2–4M token，上限 6M。盲评 + transcript 双口径审计（opened vs sitting-in-prompt）。

## 四、执行顺序

1. （本文批准后）按清单剪枝 → 单独 commit，diff 只有被测文本
2. 构造 B/C 条件 worktree 与 commit
3. 跑 18 次 replicate + 盲评 + 审计
4. 按预注册规则出最终 scorecard，删掉所有未过线的文本，失败模式转测试
