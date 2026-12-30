# eval/bench/pr-lookup-v1（PR-Bench v1.0）选题目录

- **总规模**：`60` 题（`dev=20` 迭代回归 + `ood=40` SHA-256 封存盲测），与 `eval/bench/inference-v1` 全部 `90` 题（`90` Issue + `100` `fixing_pr_refs`）**严格 0 重叠**。
- **OOD 封存摘要**：`91e94f52eb85321f8516857ac5a13624275e7c79830dbf137381e5500d7cab85`（共封存 `120` 个文件：40 `prompt.md` + 40 `case_meta.json` + 40 `oracle.json`）。
- **时间跨度**：`dev` 覆盖 7 个月（2025-06 ~ 2026-12）；`ood` 覆盖 **15 个不同月份（2025-03 ~ 2026-12）**。

## 一、`dev` 集（20 题，用于迭代与回归）

| ID | 轨道 | 域 | 硬件 | 期望状态 | 目标来源 / 答案锚点 | Tag 真值矩阵 | 核心考法 |
|---|---|---|---|---|---|---|---|
| `dev_t1_01` | `T1_post_merge` | `pd` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#18509 → `vllm-ascend#15591` | `v0.26.0rc1:AFFECTED` | KV Pool lookup 只查 dcp0 导致假命中、load 失败 |
| `dev_t1_02` | `T1_post_merge` | `pd` | A2/A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#15238 → `vllm-ascend#12097` | `v0.23.0:AFFECTED` | PD load-balance proxy 将后端 4xx 响应错转为客户端 500 并无效重试 |
| `dev_t1_03` | `T1_post_merge` | `dist` | A5 | `ALREADY_FIXED` | vllm-project/vllm-ascend#19948 → `vllm-ascend#19098` | `v0.30.0rc2:AFFECTED`, `v0.30.0:FIXED` | W8A8-MXFP8 + MRv2 EPLB 异步重排 staging-buffer 复用竞态静默损坏权重 |
| `dev_t1_04` | `T1_post_merge` | `ops` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#18354 → `vllm-ascend#15688` | `v0.20.2rc1:AFFECTED` | A3 v0.20.2rc1 部署星火模型触发 Triton RoPE 算子 UB overflow |
| `dev_t1_05` | `T1_post_merge` | `ops` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#22797 → `vllm-ascend#19871` | `v0.30.0:AFFECTED` | KDAStateCopyPlan._launch 参数个数不匹配崩溃 (expects 21, got 18) |
| `dev_t1_06` | `T1_post_merge` | `ops` | A2/A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#12892 → `vllm-ascend#8647` | `v0.18.0:AFFECTED`, `v0.19.1rc1:FIXED` | PD Decode 收到 pure-prefill 批次在 MLAPO 路径报 AttributeError（PR 标题仅 2 词） |
| `dev_t1_07` | `T1_post_merge` | `runtime` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#1731 → `vllm-ascend#1416` | `v0.9.0rc2:AFFECTED` | Qwen2.5-VL V1 引擎 AIV 硬件 DumpHead 越界报错，无 Python 栈 |
| `dev_t1_08` | `T1_post_merge` | `model` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#8916 → `vllm-ascend#8531`, `vllm-ascend#8764` | `v0.18.0rc1:AFFECTED` | Qwen3.5-MoE PD 分离连续运行 1x 小时无报错挂死 |
| `dev_t2_01` | `T2_preflight_audit` | `ops` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#24239` | `v0.30.0.post2:AFFECTED`, `v0.34.0rc1:AFFECTED` | 零报错双配置体检：GLM-4.6V-W8A8 TP8 必中 #24239 启动崩 vs DeepSeek-V3 TP8 安全对照组 |
| `dev_t2_02` | `T2_preflight_audit` | `dist` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#24735` | `v0.30.0.post2:AFFECTED`, `v0.34.0rc1:AFFECTED` | 零报错主动体检：DeepSeek-V4.1 PD Decode + finegrained mlp_tensor_parallel_size=2 静默乱码 |
| `dev_t2_03` | `T2_preflight_audit` | `runtime` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#25358` | `v0.30.0.post2:AFFECTED` | 长文本高并发压测口语体检：无报错全 200 但吞吐抖动、延迟隔几轮猛跳几秒 |
| `dev_t2_04` | `T2_preflight_audit` | `model` | A5 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#24593` | `v0.34.0rc1:AFFECTED` | A5 (950DT) 部署 MiniMax-M3.1-Flash 多模态 + DSpark 静默退回 FIA（需核验 transformers 5.19 行为） |
| `dev_t3_01` | `T3_hotfix_release` | `dist` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#25067` | `v0.30.0.post2:AFFECTED` | 半夜不换镜像止血 + 伪开关排雷：Qwen3-MoE W4A8 掉点（揭穿 VLLM_BATCH_INVARIANT 崩服 & fusion_ops 无效） |
| `dev_t3_02` | `T3_hotfix_release` | `runtime` | All | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#25358`, `vllm-ascend#23440` | `v0.30.0.post1:AFFECTED`, `v0.30.0.post2:AFFECTED` | 发布分叉与回移核验：v0.30.0.post1 误打 main 已撤回 vs post2 缺修复 + #25358/#23440 回移可行性 |
| `dev_t3_03` | `T3_hotfix_release` | `pd` | All | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23459`, `vllm-ascend#23875`, `vllm-ascend#24578` | `v0.30.0.post2:AFFECTED` | 2026-12-01~12-11 EPLB 与 Mooncake/KV Pool 生产 BugFix 半月复盘及 post2 受影响判定 |
| `dev_t3_04` | `T3_hotfix_release` | `model` | A2/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23193`, `vllm-ascend#24207` | `v0.30.0.post2:AFFECTED` | 近期多模态/投机推理紧急排查：Qwen3.8-27B DFlash2 精度问题 (#23193) 与 A2 PD MTP dummy run 挂死 (#24207) |
| `dev_t4_01` | `T4a_unfixed_neg` | `dist` | A3 | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#14296 → `NO_EXISTING_FIX` | — | 未修负样本：16 卡 A3 GLM-5.2 enable_dsa_cp 引擎启动 AIV AllGather 超时挂死 |
| `dev_t4_02` | `T4a_unfixed_neg` | `runtime` | 310P | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#19726 → `NO_EXISTING_FIX` | — | 未修负样本：310P determine_available_memory 重复扣减其他进程显存致负 KV 预算（3.4 天后才由 #19984 修复） |
| `dev_t4_03` | `T4b_cross_repo_fixed` | `model` | A3 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm#60174 → `vllm#59759` | — | 跨仓已修 (L0 vllm)：DFlash2/DSpark + prefix caching 静默输出损坏（抗 pr_23193 诱饵误导） |
| `dev_t4_04` | `T4b_cross_repo_fixed` | `pd` | A5 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm-ascend#25642 → `torchair#4127` | — | 跨仓已修 (L-1 Ascend/torchair)：A5 v0.34.0rc1 混部 GLM-5.3 启动 NameError: PythonMod |

## 二、`ood` 集（40 题，封存终判元数据清单）

> 遵循 `eval/expert-qa-v1` 同等封存纪律：本目录仅列索引元数据与答案锚点摘要，不在此展开 `ood` 盲化题面；正式迭代请仅在 `dev` 上调优，封版终判再校验 `ood` SHA-256 并盲跑。

| ID | 轨道 | 域 | 硬件 | 期望状态 | 目标来源 / 答案锚点 | Tag 真值矩阵 |
|---|---|---|---|---|---|---|
| `ood_t1_01` | `T1_post_merge` | `pd` | A2/A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#8301 → `vllm-ascend#7235` | `v0.17.0rc1:AFFECTED`, `v0.18.0rc1:FIXED` |
| `ood_t1_02` | `T1_post_merge` | `pd` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#13356 → `vllm-ascend#12783` | `v0.23.0rc1:AFFECTED` |
| `ood_t1_03` | `T1_post_merge` | `dist` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#7635 → `vllm-ascend#7364` | `v0.17.0rc1:AFFECTED` |
| `ood_t1_04` | `T1_post_merge` | `dist` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#8569 → `vllm-ascend#8004` | `v0.18.0rc1:AFFECTED` |
| `ood_t1_05` | `T1_post_merge` | `dist` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#4273 → `vllm-ascend#4014` | `v0.11.0rc1:AFFECTED` |
| `ood_t1_06` | `T1_post_merge` | `dist` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#2226 → `vllm-ascend#2183` | `v0.9.1rc2:AFFECTED` |
| `ood_t1_07` | `T1_post_merge` | `ops` | A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#15815 → `vllm-ascend#14030` | `v0.26.0rc1:AFFECTED` |
| `ood_t1_08` | `T1_post_merge` | `ops` | A5 | `ALREADY_FIXED` | vllm-project/vllm-ascend#7988 → `vllm-ascend#7573` | `v0.17.0rc1:AFFECTED` |
| `ood_t1_09` | `T1_post_merge` | `ops` | 310P | `ALREADY_FIXED` | vllm-project/vllm-ascend#9769 → `vllm-ascend#9104` | `v0.19.1rc1:AFFECTED` |
| `ood_t1_10` | `T1_post_merge` | `ops` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#4889 → `vllm-ascend#4245` | `v0.11.0rc3:AFFECTED` |
| `ood_t1_11` | `T1_post_merge` | `ops` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#900 → `vllm-ascend#391` | `v0.8.5rc1:AFFECTED` |
| `ood_t1_12` | `T1_post_merge` | `runtime` | A2/A3 | `ALREADY_FIXED` | vllm-project/vllm-ascend#12050 → `vllm-ascend#11389` | `v0.21.0rc1:AFFECTED` |
| `ood_t1_13` | `T1_post_merge` | `runtime` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#4863 → `vllm-ascend#3719` | `v0.11.0rc3:AFFECTED` |
| `ood_t1_14` | `T1_post_merge` | `runtime` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#1592 → `vllm-ascend#475`, `vllm-ascend#555` | `v0.7.3.post1:AFFECTED` |
| `ood_t1_15` | `T1_post_merge` | `model` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#21818 → `vllm-ascend#20830` | `v0.30.0:AFFECTED` |
| `ood_t1_16` | `T1_post_merge` | `model` | A2 | `ALREADY_FIXED` | vllm-project/vllm-ascend#7494 → `vllm-ascend#7148` | `v0.16.0rc1:AFFECTED` |
| `ood_t2_01` | `T2_preflight_audit` | `pd` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#18476` | `v0.30.0.post2:AFFECTED`, `v0.32.0rc1:AFFECTED`, `v0.34.0rc1:FIXED` |
| `ood_t2_02` | `T2_preflight_audit` | `pd` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#20914` | `v0.30.0.post2:AFFECTED`, `v0.32.0rc1:AFFECTED`, `v0.34.0rc1:FIXED` |
| `ood_t2_03` | `T2_preflight_audit` | `dist` | A5 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#17961` | `v0.29.0.rc1:AFFECTED`, `v0.30.0.post2:FIXED` |
| `ood_t2_04` | `T2_preflight_audit` | `dist` | A2/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#18521` | `v0.30.0.post2:AFFECTED`, `v0.32.0rc1:FIXED` |
| `ood_t2_05` | `T2_preflight_audit` | `ops` | A5 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#21399` | `v0.32.0rc1:AFFECTED`, `v0.34.0rc1:FIXED` |
| `ood_t2_06` | `T2_preflight_audit` | `runtime` | A2/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23030`, `vllm-ascend#24002` | `v0.30.0.post2:AFFECTED`, `v0.34.0rc1:PARTIAL` |
| `ood_t2_07` | `T2_preflight_audit` | `model` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#19165`, `vllm-ascend#18612` | `v0.30.0.post2:AFFECTED`, `v0.32.0rc1:PARTIAL`, `v0.34.0rc1:FIXED` |
| `ood_t2_08` | `T2_preflight_audit` | `model` | 310P/A3 | `CLEAN_SAFE` | 配置/运维场景 → `CLEAN_SAFE` | `v0.30.0.post2:SAFE`, `v0.34.0rc1:SAFE` |
| `ood_t3_01` | `T3_hotfix_release` | `pd` | A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#19877`, `vllm-ascend#19578` | `v0.30.0.post2:AFFECTED`, `v0.32.0rc1:FIXED` |
| `ood_t3_02` | `T3_hotfix_release` | `pd` | A2/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#11459`, `vllm-ascend#19213` | `v0.23.0:AFFECTED`, `v0.24.0rc1:PARTIAL`, `v0.32.0rc1:FIXED` |
| `ood_t3_03` | `T3_hotfix_release` | `runtime` | A2 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23529` | `v0.30.0.post2:AFFECTED`, `v0.34.0rc1:AFFECTED` |
| `ood_t3_04` | `T3_hotfix_release` | `runtime` | 310P | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23881` | `v0.30.0.post2:AFFECTED`, `v0.34.0rc1:AFFECTED` |
| `ood_t3_05` | `T3_hotfix_release` | `ops` | A5 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#21057` | `v0.32.0rc1:AFFECTED`, `v0.34.0rc1:FIXED` |
| `ood_t3_06` | `T3_hotfix_release` | `runtime` | A2/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#16970`, `vllm-ascend#23137` | `v0.27.1rc1:AFFECTED`, `v0.30.0.post2:PARTIAL`, `v0.34.0rc1:FIXED` |
| `ood_t3_07` | `T3_hotfix_release` | `model` | All | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#23323`, `vllm-ascend#24297` | `v0.32.0rc1:AFFECTED`, `v0.34.0rc1:AFFECTED` |
| `ood_t3_08` | `T3_hotfix_release` | `model` | 310P/A3 | `ALREADY_FIXED` | 配置/运维场景 → `vllm-ascend#14342`, `vllm-ascend#16728` | `v0.26.0rc2:AFFECTED`, `v0.27.1rc1:PARTIAL`, `v0.30.0.post2:FIXED` |
| `ood_t4_01` | `T4a_unfixed_neg` | `pd` | A3 | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#13478 → `NO_EXISTING_FIX` | — |
| `ood_t4_02` | `T4a_unfixed_neg` | `dist` | A2/A3 | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#13792 → `NO_EXISTING_FIX` | — |
| `ood_t4_03` | `T4a_unfixed_neg` | `dist` | A3/A5 | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#23035 → `NO_EXISTING_FIX` | — |
| `ood_t4_04` | `T4a_unfixed_neg` | `model` | A3 | `NO_EXISTING_FIX` | vllm-project/vllm-ascend#20550 → `NO_EXISTING_FIX` | — |
| `ood_t4_05` | `T4b_cross_repo_fixed` | `pd` | A2/A3 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm-ascend#10532 → `Mooncake#1624` | — |
| `ood_t4_06` | `T4b_cross_repo_fixed` | `ops` | A3 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm-ascend#14926 → `ops-transformer#9069` | — |
| `ood_t4_07` | `T4b_cross_repo_fixed` | `runtime` | A2/A3 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm-ascend#19272 → `opbase#658` | — |
| `ood_t4_08` | `T4b_cross_repo_fixed` | `model` | A3 | `CROSS_REPO_ALREADY_FIXED` | vllm-project/vllm-ascend#10710 → `vllm#43447` | — |
