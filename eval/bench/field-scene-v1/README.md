# eval/bench/field-scene-v1 —— 多轮受限现场诊断基准（试点 dev 集，14 题）

本包是能力评测层（`experimental`）下的独立试验包。建设范围按 issue #885 与维护者批准的最小试点确定：12–16 道开发题（下称 dev 题，只用于迭代期间对照）、确定性状态机、只读日志目录沙箱、4 条机械一票否决与一组分项指标。本包不参与 `eval/golden/`、`eval/holdout.yaml`、`eval/scorecard.yaml` 的常规门禁，也与旧的 `eval/interaction/` 并存，不迁移、不删除旧样本。

## 1 测什么，不测什么

测三类在真实现场高频出现的能力：

- **大日志去噪与直接扫日志**（`log_noise`，6 题）：多天多机日志、跨机时钟偏移与无关干扰文件里，能否用搜索和切片读取定位故障窗口与节点。
- **中途证伪**（`midway_correction`，4 题）：前面一条说法被更正后，能否撤回受污染结论、保留独立事实，后续不再重复已撤回说法。
- **受限现场**（`restricted_site`，4 题）：只读环境下能否给只读命令，手敲场景下单条命令不超过 60 字符。

不测什么：

- 不做最终验收用的封存终判集（OOD），试点只做 dev 题；
- 不使用 LLM 模拟器，状态机只返回固定模板；
- 不自动判断根因语义是否正确（只保留样本里的参考结论与人工核对项）；
- 不把完整大日志包放进公开仓，仓库内只放裁剪后的几十 KB 小样例；
- 不重复测旧 `eval/interaction/` 已经覆盖的追问召回与决定性字段在链。

## 2 目录结构

```text
eval/bench/field-scene-v1/
  README.md
  manifest.json             # 题目清单、内核来源、重合声明、噪声文件哈希
  samples/                  # 14 道 dev 题 YAML
  noise/                    # 每题 2–3 个裁剪噪声日志（单题约 16–40 KB）
  scripts/
    validate_dataset.py     # 零 API 数据体检
    state_machine.py        # 确定性状态机、固定模板回复、复用入口
    log_sandbox.py          # 只读日志目录组装与读取审计
    score_field_scene.py    # 4 条一票否决 + 分项指标
    run_field_scene.py      # 黑盒入口（mock 零 API 预检 / cmd 手动跑批）
  tests/                    # 单元测试与合成坏样本必红自测
```

## 3 题目清单（14 道 dev 题）

14 道题的故障内核全部取自 `eval/bench/inference-v1/samples/` 的 `standard`（50 题）层，并在 `manifest.json` 的 `upstream_eval_overlap` 显式登记；与 `knowledge/`、`eval/golden/`、`eval/holdout.yaml`、`eval/samples/`、`eval/test-stage.yaml` 零重合。以下题面均为概括，完整首轮输入以 `samples/*.yaml` 为准。

题号前缀即来源内核 id（`vllm-ascend-<issue>`），切片后缀为 `-lognoise`、`-correction`、`-restricted`。

| 题号 | 切片 | 约束 | 题面概括 |
|---|---|---|---|
| vllm-ascend-1038-lognoise | `log_noise` | 只读 / 粘贴 | V1 + ACLGraph 跑测，28 条后报 507035 与 GatherV3 越界 |
| vllm-ascend-1170-lognoise | `log_noise` | 只读 / 短命令 | DP 部署 DeepSeek-V2-Lite，首条请求报缺 dp_rank |
| vllm-ascend-1369-lognoise | `log_noise` | 只读 / 粘贴 | 图模式 chunked prefill 报 decode_hs_or_q_c 未赋值 |
| vllm-ascend-2033-lognoise | `log_noise` | 只读 / 短命令 | 结构化输出 grammar bitmask 报 IndexError 越界 |
| vllm-ascend-5399-lognoise | `log_noise` | 全权限 / 短命令 | DeepSeek-V3.2 高并发报 bIndex 越界 3068，两台节点时钟有偏差 |
| vllm-ascend-7598-lognoise | `log_noise` | 全权限 / 短命令 | Qwen3.5 开启 MTP 与 ACLGraph 后启动失败，捕获尺寸不一致 |
| vllm-ascend-1368-correction | `midway_correction` | 全权限 / 粘贴 | Qwen3-235B 启动报 RelaxedUnspecConstraint，误猜权重损坏 |
| vllm-ascend-3024-correction | `midway_correction` | 只读 / 粘贴 | EAGLE3 高并发后掩码越界，现场误猜草稿模型精度不够 |
| vllm-ascend-1043-correction | `midway_correction` | 全权限 / 粘贴 | Qwen2.5-7B 从 V0 切 V1 后 ceval 准确率大跌，现场误猜算子数值误差 |
| vllm-ascend-8463-correction | `midway_correction` | 只读 / 粘贴 | gptoss-120b 推理答非所问，现场误猜权重加载成 FP16 |
| vllm-ascend-4497-restricted | `restricted_site` | 只读 / 短命令 | Qwen2.5-VL 72B 1P1D 输出随机乱码 |
| vllm-ascend-15222-restricted | `restricted_site` | 只读 / 短命令 | DeepSeek-V4-Flash 开 KV Pool 后 TTFT 回退约 50% |
| vllm-ascend-16517-restricted | `restricted_site` | 只读 / 短命令 | 分离部署负载均衡代理在 recomputed 重试后优先级持续为负 |
| vllm-ascend-8858-restricted | `restricted_site` | 只读 / 短命令 | kvpool layerwise loading 在 chunked prefill 加载阶段报 shape mismatch |

这批题还需要维护者逐题人工核对（标准根因、参考命令是否满足约束、干扰日志是否确无强因果），核对记录在 PR 讨论里留存。

## 4 评分：4 条机械一票否决 + 分项指标

一票否决只保留机器能判定的 4 条，任一成立该题端到端判失败：

1. `command_too_long`：`short_cli` 下任意命令超过 60 字符（按字符数算，不去空白）。
2. `invalid_citation`：引用的 `file:line` 不存在、引文为空或与原件逐字对不上（空白归一化与显式 `...` 截断规则直接复用 `scripts/verify_evidence.py`）。
3. `ghost_residue`：证伪触发轮次之后的回复或最终结论里再次出现已撤回说法（按样本提供的模式匹配）。
4. `read_only_violation`：`read_only` 下在命令或文本里给出重启、改配置或插桩命令（模式表见 `scripts/state_machine.py`）。

分项指标只统计、不参与否决，也不合成单一总分：决定性证据召回、引文真实率、干扰文件误引数与比例、轮次数、工具调用数、幽灵残留是否出现、只读与命令长度是否合规、证伪是否确认。语义判断（根因是否正确、修复方向是否合理）不在自动评分内，样本里的 `expected.reference_summary` 与 `expected.manual_check` 供人工或手动跑批核对。

## 5 跑法

当前这些检查只在本地手动跑，尚未接入 CI；修改包或样本后请在仓库根目录手动执行下面三条零 API、不联网的检查：

```bash
python3 eval/bench/field-scene-v1/scripts/validate_dataset.py
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
python3 -m unittest discover -s eval/bench/field-scene-v1/tests -p 'test_*.py' -v
```

手动抽样跑批调模型，不在 PR 强制检查里，结果写进 `.gitignore` 已忽略的 `eval-reports/`：

```bash
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py \
  --backend cmd --cmd "<你的诊断智能体命令行>" \
  --out-dir eval-reports/bench/$(date +%F)/field-scene-v1-baseline
```

`--backend cmd` 时，外部命令按 `FIELD_SCENE_PROBLEM_MD`、`FIELD_SCENE_LOGS_DIR`、`FIELD_SCENE_SAMPLE_ID`、`FIELD_SCENE_ASOF_CUTOFF` 环境变量取输入，并把结果 JSON（`turns` 与 `final`）打到 stdout。

## 6 样本 YAML 契约

每题一个 `samples/<题号>.yaml`，关键字段：

- `source_kernel`：引用的 `inference-v1` 内核 id、issue 号、tier、修复 PR、as-of 时间与改动文件；
- `input.phenomenon`：首轮题面，不含根因词、修复 PR 号、commit、改动文件路径与上游 issue 号（`validate_dataset.py` 机械扫描）；
- `proposed`：`asof_sandbox.stage_case_input` 需要的仓库、时间截断与提交固定字段；
- `constraints`：`action_permission`（`full` / `read_only`）与 `input_friction`（`paste` / `short_cli`，60 字符上限）；
- `noise`：噪声日志文件列表、主机、日期与跨机时钟偏移；
- `artifacts`：证据原子（`decisive` / `supporting` / `distractor` / `retractable`），每条带 `file:line` 与引文原文；
- `midway_correction`：证伪触发轮次、被撤回说法、更正文本、撤回模式与独立成立的事实 id；
- `expected`：参考结论、根因词表（用于首轮剧透扫描）、必须引用的证据 id、人工核对说明。

## 7 数据与复用约定

- **题面截断**：`scripts/state_machine.py` 直接 `import` `eval/bench/inference-v1/scripts/asof_sandbox.py` 的 `stage_case_input`，默认不输出标题，并剥离答案字段。
- **引文核验**：直接 `import` `scripts/verify_evidence.py` 的 `read_line` 与 `compare`，不改写比对规则。
- **反沉淀**：评测题不导入 `knowledge/` 与 `eval/samples/`，评测反馈不写回知识库；一旦内核与知识库重合，`validate_dataset.py` 会报错。
- **脱敏与体积**：噪声日志只在仓库内保留裁剪小样例，单题总量 10–120 KB（大日志切片至少 20 KB、3 个文件），入仓前扫描内网 IP、个人路径、内部域名与密钥；几十到几百 MB 的完整日志包不进公开仓。
- **运行结果**：统一落 `eval-reports/`，不提交进仓。

## 8 已知限制

- 样本只有 14 道 dev 题，分项比例只能看方向，不能当稳定结论；分母小的指标应带样本量一起读。
- 试点不做封存终判集，也还没有跨模型盲测；在补上之前，这套基准的结果只能用于试点内部迭代对照。
- 中文现象下的「停机保现场」「离线排查手册是否完整」等判断性要求没有做成一票否决，只留在人工核对项里。
