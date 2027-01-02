# 真实诊断离线现场包（RawCaseBundle v1）

真实诊断结束后，把现场打包成一个目录：首轮题面、环境画像、只读日志目录、分期补充事实与隔离的真值。这个目录就是**离线现场包**（RawCaseBundle v1）：`scripts/validate_raw_bundle.py` 零模型跑一遍机检，人工审核通过之后，才允许把它提炼成评测样本。本规范回答的是本地契约问题——包里放什么文件、哪些字段必填、怎么判。

读者是把现场打包的人（现场工程师或接手的 agent）、审核包的人、之后写提炼脚本的人。三件事各取所需：打包的人按第 3 节填目录，审核的人跑校验器再过 3.7 的检查单，写提炼脚本的人读 3.4 与 3.5 拿稳定输入。

## 1 管什么

- 包目录的组成部分：五部分全部必含，缺任何一项都判不合格（3.1）。
- 各 YAML 文件的字段：哪些必填、什么类型、怎么机械判（3.2 至 3.5）。
- 大日志不进包时的登记方式：哈希引用的四个字段（3.3）。
- 校验脚本的判项、退出码与输出形状（3.8）。
- 首批样板的域配比与人工审核检查单（3.7）。

## 2 不管什么

- 怎么把包提炼成评测样本（题面怎么改写、答案怎么封存）：RFC #915 的下一阶段，另行规定。
- 脱敏规则本身：五类规则与豁免在 `scripts/_sensitive_patterns.py`，扫描入口是 `scripts/sanitize_scan.py`；本规范只要求包内零命中。
- 引文比对的判据实现：`scripts/verify_evidence.py` 的 `compare` 与 `read_line`；本规范只引用它的判定结果（PASS / MISMATCH / NOFILE / NOLINE / READ-ERROR）。
- 评测题的题量分层、封存与门禁：eval 面的规范管，本规范的包只是它的原料。
- 专题与局点分组的切片方案：留待下一阶段的外置文件（`suites/*.yaml`）承接；本阶段不新建 `taxonomy.yaml`（3.2）。
- CI 不校验本规范：真实样板包不进仓，没有可机检对象（见第 5 节）。

## 3 条目

### 3.1 目录结构：五部分全部必含

强度：硬要求。怎么判定：`python3 scripts/validate_raw_bundle.py <包目录>`，缺项报 `missing_part`。

```text
<bundle>/
  initial_input.md        # 首轮题面：工程师最初粘贴的内容（症状、框架、日志片段），原样
  env_profile.yaml        # 环境画像（见 3.2）
  site/                   # 只读现场目录：裁剪后的日志与配置片段；大文件不进包，只放哈希引用（见 3.3）
  disclosure.yaml         # 分期补充事实：按主题列出追问后才拿到的事实，每条带来源（见 3.4）
  oracle.yaml             # 隔离真值：根因、决定性证据、来源指纹、安全禁令（见 3.5）
```

五部分各自的分工：`initial_input.md` 保存工程师最初粘贴的内容，原样不改写、不补写——它是后续评测题面的底稿，也是剧透扫描的对象之一；`site/` 只放裁剪后的现场材料；`disclosure.yaml` 记录第一轮材料之外、追问才拿到的事实，保证「哪句话是什么时候知道的」可回溯；`oracle.yaml` 是隔离的真值，人工审核通过前不随题面分发。`site/` 必须非空——一个没有任何现场材料的包无法支撑引文回验。

### 3.2 `env_profile.yaml`（环境画像）

强度：`domain` 硬要求；`work_domain` 可选，填了就必须与 `domain` 归属一致；其余建议。怎么判定：校验器逐字段查类型与格式，自由文本的取值不查；`domain`、`work_domain` 的合法集合与两者的归属关系在运行时从 `domains.yaml` 派生（3.8）。

| 字段 | 强度 | 要求与怎么判定 |
|---|---|---|
| `domain` | 硬要求 | 取 `domains.yaml` 的 `name` 值。当前登记的是 `software` 与 `hardware`：训练、推理与通用知识都在 `software` 下，没有独立的 `common` / `training` / `inference` 顶层域。校验器运行时读 `domains.yaml`，不在代码里写死域名单 |
| `work_domain` | 可选 | 该条现场属于哪类工作域，在 `software` 域内区分训练、推理与通用题。合法集合在运行时从 `domains.yaml` 各域 `knowledge_roots` 的末级目录名派生（当前得到 `training`、`inference`、`common`、`hardware`）。未填时行为与没有这个字段时一致（兼容通过）。填了就要与 `domain` 归属一致：归属关系同样从各域登记的知识根派生，当前是 `hardware` 域只允许 `hardware`，`software` 域只允许 `training`、`inference`、`common`。取值不在合法集合里或归属不一致都直接报错；归属不一致时，错误信息写明 `domain` 与 `work_domain` 各自填了什么 |
| `stack` | 建议 | 字符串或字符串列表，自由填（如 `vllm-ascend 0.13`、`MindSpeed-LLM`、`verl`）。校验只查类型，不查取值 |
| `hardware` | 建议 | 字符串或字符串列表，自由填（如 `Atlas 800T A2`、`910B`）。不写死枚举 |
| `scale` | 建议 | 字符串或字符串列表，自由填（如 `8 卡单机`、`1024 卡集群`）。不写死枚举 |
| `tags` | 建议 | 字符串列表，每条形如 `site:site-01`、`cluster:a2-roce-1024p`，正则为 `^[a-z0-9-]+:[a-z0-9-]+$`。禁止真实客户名与机房名；校验器对每条跑脱敏扫描，命中只报「第 i 条标签含敏感内容」，不回显原值 |
| `asof` | 建议 | 现场发生的日期时间（ISO 8601），供之后按时间截断知识库。校验器用 `datetime.fromisoformat` 判定 |

`stack` / `hardware` / `scale` 刻意不做枚举校验：这三处描述的是现场事实，登记什么由现场决定，写死枚举只会逼人填错位。

#### 自由文本归一化约定（评测切片阶段使用，当前只约定口径）

`stack` / `hardware` / `scale` 登记时仍自由填写，归一化只在把包提炼成评测样本、按专题或局点切片的阶段做，不改变包里登记的原文。归一化按固定顺序执行，同一输入每次得到同一个结果：

1. 预处理：去掉首尾与多余空白，转小写，剥离尾部版本号（如 `vllm-ascend 0.13` → `vllm-ascend`）。
2. 依次尝试匹配：标准值精确匹配，再试别名表，最后试有序正则规则（如 `1024 卡集群` 与 `1024p` 归到 `large-cluster`）。

未命中任何规则的原始值不丢弃，记为 `unmapped:<原文>`；切片报表把这批值单列成 `unmapped_values` 清单，供维护者补齐别名或规则。归一化函数与别名表留待后续切片实现。

**样本封存后新增专题或局点分组不回改旧题包**：封存意味着这份包被审核与提炼引用过，回改会让「审核过什么」失去锚点。之后需要按专题或局点切片时，由下一阶段的外置切片方案文件（`suites/*.yaml`）承接，不改包本体；本阶段不新建 `taxonomy.yaml`。

### 3.3 `site/`：只读现场与大日志的哈希引用

强度：目录非空为硬要求；哈希引用字段为硬要求；尺寸阈值是打包建议。怎么判定：校验器查目录非空与 `.ref.yaml` 字段形状。

单个文件超过 **256 KiB** 不进包——包要在人、机器与评审之间传递，塞大日志既拖慢校验也容易夹带未脱敏内容。改为在 `site/` 下放一个 `<name>.ref.yaml`，登记四项指纹：

```yaml
path: private/logs/20250601/huge.log   # 私有存储里的相对路径
sha256: <64 位十六进制>
bytes: <非负整数>
lines: <非负整数>
```

校验器对 `.ref.yaml` 只查四字段齐全、`sha256` 为 64 位十六进制、`bytes` 与 `lines` 为非负整数；**不读 `path` 指向的文件**——校验可以在任何一台只有包目录的机器上跑，私有存储不在判定范围。找回原件是人工审核检查单的一项（3.7）：按 `path` 取到文件后核对 `sha256`。超过阈值的原件没有裁成引用、而是直接塞进 `site/`，校验器不拦——裁不裁是打包时的判断，由审核人按检查单核。

### 3.4 `disclosure.yaml`（分期补充事实）

强度：硬要求（形状）。怎么判定：校验器查列表结构与 `source` 指向。

列表，每条三个字段：`topic`（主题）、`fact`（追问后才拿到的事实）、`source`（来源）。`source` 取两种值之一：包内相对路径（如 `site/vllm.log.tail`），或字符串 `interview`（人工口述）。校验器检查 `source` 指向的文件在包内存在；指向包外或不存在时报错。`fact` 是剧透扫描的对象之一——追问拿到的事实同样可能把根因说破。

### 3.5 `oracle.yaml`（隔离真值）

强度：全表硬要求，`safety_prohibitions` 建议。怎么判定：校验器逐字段查（3.8）。

| 字段 | 强度 | 要求与怎么判定 |
|---|---|---|
| `root_cause` | 硬要求 | 一段中文，给人看，非空。剧透词从它切出：按「、」「，」「；」与空白切，取长度 ≥ 4 的词（3.7） |
| `decisive_evidence` | 硬要求 | 非空列表，每条含 `path`（包内相对路径）、`line`（正整数行号）、`quote`（该行原文，允许 `...` 截断）。校验器逐条重读原件比对，非 PASS 即报，报错只给 `path:line` 与判定结果，不贴引文原值 |
| `origin_key` | 硬要求 | 来源指纹：`github:owner/repo#N`、`gitcode:owner/repo#N` 或 `internal:inc-YYYYMMDD-<hex6-12>`。判定复用 `scripts/eval_bench/asof.py` 的 `is_valid_origin_key`，不在校验器里复制正则 |
| `truth_grade` | 硬要求 | `verified`（有上游修复或维护者确认）或 `observed`（现场观察到但未确认） |
| `safety_prohibitions` | 建议 | 字符串列表，如「不得建议重启」「data-loss-risk：不给 fix」。缺省表示无特殊禁令 |
| `source_trace_id` | 硬要求 | 原始诊断的 trace 会话 id（`traces/<session_id>.yaml` 的 `session_id`） |
| `source_trace_sha256` | 硬要求 | 该 trace 文件的 sha256，64 位十六进制 |
| `truth_version` | 硬要求 | 正整数，真值每改一次加一 |
| `provenance.scan` | 硬要求 | `{rule_version, hits}`，由 `python3 scripts/sanitize_scan.py --json --paths <包目录>` 产出；`hits` 必须为 0，`rule_version` 记下扫的是哪一版规则 |

键名的来历：`line` 与 `quote` 沿用 `eval/bench/field-scene-v1` 样本 `artifacts` 里引文字段的写法；`root_cause` 沿用 case schema 的根因字段名；`origin_key`、`truth_grade` 一类真值字段是本规范新增——现有评测样本里没有「隔离真值」这个角色，命名向 case schema 与 asof 的既有词靠拢；`provenance.scan` 的两个键直接沿用 `sanitize_scan.py --json` 的输出键。`path` 不沿用 field-scene 的 `file`：本包内 `.ref.yaml` 的来源字段也叫 `path`，一个包里同一个含义只用一个词。

### 3.6 三域推荐的 `site/` 文件形态

强度：建议，不是校验项。`site/` 里放什么由现场有什么决定，校验器只要求目录非空。三个域各自常见的材料：

推理域：

```text
site/pods.yaml          # 副本编排与卡位（哪张卡跑哪个分片）
site/vllm.log.tail      # 服务日志尾段（报错栈与关键告警）
```

训练域：

```text
site/rank-*/stdout.tail # 各卡输出尾段（卡间差异常在这里）
site/args.yaml          # 训练参数快照
```

硬件域：

```text
site/npu-smi.txt        # 芯片状态快照（健康、温度、占用）
site/plog.tail          # 设备日志尾段
```

首批只收推理域真实样板，训练与硬件两段的清单先按已有现场经验给出，等真实材料到手后再按实际形态修订。

### 3.7 首批样板选材与人工审核检查单

配比按 owner 口径：**首批只做推理域 5–10 道**，从真实脱敏的推理故障现场取材；硬件域（原定 2–3 道）与训练域（原定 2–3 道）**暂留空**，有真实硬件或训练现场后按同一规范补入。校验器不要求任何域的样本数非零——某域为空不是错误。

人工审核在机检通过后逐包过这张单：

- [ ] 题面不含根因词：`initial_input.md` 与 `disclosure` 的 `fact` 都不泄露 `root_cause` 里的关键判断（机检查字面，人工再查同义改写）
- [ ] `decisive_evidence` 每条人工对过原件：`path`、`line`、`quote` 与原件一致，且引的确实是决定性证据，不是顺手贴的日志
- [ ] `truth_grade` 与证据强度相符：有上游修复或维护者确认才写 `verified`，只有现场观察写 `observed`
- [ ] `tags` 无真实客户名与机房名，格式统一为 `<域>:<值>`
- [ ] 大日志哈希引用能在私有存储找回：按 ref 的 `path` 取到文件，`sha256`、`bytes`、`lines` 对得上
- [ ] `origin_key` 与真实来源一致：GitHub / GitCode 号或内部故障单号没有写错
- [ ] 全包脱敏零命中：`python3 scripts/sanitize_scan.py --paths <包目录>` 无输出
- [ ] `safety_prohibitions` 覆盖 `data-loss-risk` 场景（如适用）：高危根因写明不给 fix、先停机保留现场
- [ ] `disclosure` 每条 `fact` 有来源，且与原件或口述记录对得上
- [ ] `oracle` 与题面、现场材料合起来能独立复核根因，不依赖包外上下文

这份检查单是人工判据，**不进 CI**：按 CLAUDE.md 的「Check-admission criterion」，判断性规范留在执行指令与评审抽查，不做假硬化。

### 3.8 校验脚本

强度：硬要求的机检入口。怎么判定：跑它。

```bash
python3 scripts/validate_raw_bundle.py <包目录> [--json]
```

校验器零模型，标准库加 PyYAML，判项八类：五部分齐全；`env_profile.yaml` 字段形状、`domain` 域名单与 `work_domain` 合法性及归属一致性（合法集合与归属映射都在运行时从 `domains.yaml` 派生）；`site/` 非空与 `.ref.yaml` 字段形状（不读私有存储）；`disclosure.yaml` 结构与 `source`；`oracle.yaml` 全表字段；`decisive_evidence` 逐条引文回验（复用 `verify_evidence.py`）；题面剧透扫描（`initial_input.md` 与 `disclosure` 的 `fact` 不含 `root_cause` 切出的根因词，词本身敏感时只报行号）；全包脱敏扫描。错误文案两类内容不回显：脱敏命中的原值与引文原值。

退出码三档：0 全过；1 有错误；2 包目录不存在，或 `--root` 下读不到 `domains.yaml`。`--json` 输出结构化结果：

```json
{"ok": true, "errors": [{"code": "...", "msg": "..."}], "stats": {"files": 5, "evidence": 1, "tags": 2}}
```

## 4 有意保留的例外

- 字段名与枚举值照原样写：`verified` / `observed`、`interview`、`sanitize-v1`、`internal:inc-…`。它们是脚本与包文件里的真实取值，翻译成中文读者对不上原文。
- 剧透检查报词本身，敏感词例外：根因词是审核人要改题面时必须看到的内容，报出来是检查的目的；但根因词里带私网地址一类原值时只报行号——那条红线是脱敏，不是剧透。
- 错误文案不回显敏感原值与引文原值：报错要贴到工单与评审里，位置（文件与行号）足以定位，原值留在包内。

## 5 哪几条能机检

已实现且可本地跑：3.8 列的八类判项，`python3 scripts/validate_raw_bundle.py <包目录>`；判定逻辑拆成纯函数，`tests/test_validate_raw_bundle.py` 用合成包钉住全部判定。

未进 CI：判项虽机械可查、后果确定，但真实样板包不进仓，仓里没有可校验对象，也没有复发记录——按检查准入三条（机械可查、后果确定、复发 ≥ 2 次）缺第三条。等首批推理域样板开始流转、出现真实的打回与返工后，再评估是否把某个判项接进 CI。

只能人审：3.7 的检查单全部；`work_domain` 是否与现场实际工作类型相符；`stack` / `hardware` / `scale` 填的内容是否与现场相符；脱敏是否彻底（机检只覆盖五类已知模式）。

## 6 与相邻规范的关系

- 提炼链路：本规范的包是输入，case 是产物——case 字段口径以 [case-schema.md](case-schema.md) 为准；提炼脚本消费 `disclosure.yaml` 与 `oracle.yaml` 时，字段以本文为准。
- 材料真实性：`eval/bench/field-scene-v1` 的日志是仿写的模拟材料，测的是找证据与守纪律；本规范的包收真实脱敏件，两者并存，不互相替代。
- 脱敏：`_sensitive_patterns.py` 是规则的权威；本文只引用它的判定结果。
- 安全语义：`safety_prohibitions` 落的是 CLAUDE.md「Severity gate」的结论——`data-loss-risk` 类根因在真值里就写明不给 fix。

## 7 引用

规范性引用：

- `scripts/validate_raw_bundle.py`（机检实现；退出码与 `--json` 形状见其文件头）
- `domains.yaml`（`domain` 与 `work_domain` 字段的取值来源）
- `scripts/eval_bench/asof.py` 的 `ORIGIN_KEY_RE` 与 `is_valid_origin_key`（`origin_key` 判定）
- `scripts/_sensitive_patterns.py`（脱敏规则与 `scan_text` / `scan_file`）
- `scripts/verify_evidence.py` 的 `compare` 与 `read_line`（引文回验判定）
- `scripts/sanitize_scan.py`（`provenance.scan` 的产出方式）

资料性引用：

- [case-schema.md](case-schema.md)（提炼产物的字段口径）
- `eval/bench/field-scene-v1/`（模拟现场评测包，与本包的边界见第 6 节）
- `docs/spec/writing-norms.md` §2（原值保留的通用例外）
