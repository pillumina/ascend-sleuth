# 多模态/投机推理双故障紧急排查与止血评估

我们有两套运行在 `quay.io/ascend/vllm-ascend:v0.30.0.post2` 上的投机推理业务同时报障，请在截至 `2026-12-11T09:01:00Z` 的历史提交中精准定位修复 PR，确认 `v0.30.0.post2` 状态，并给出止血边界：

## 故障 A（A3：Qwen3.8-27B + DFlash2 并发精度异常）
- 配置：Atlas A3，`Qwen3.8-27B` + DFlash2 投机推理（使用 anchor-first query layout，每请求打包 `K` 个 draft query tokens 而非 `1 + K`）。
- 现象：单请求测试精度完全正常，但并发 batch 打包（packed batches）时输出出现跨请求串扰/乱码，怀疑 DFlash2 分组卷积步长未按实际 query layout 对齐。

## 故障 B（A2：PD 分离 + DP>1 + Eager MTP 空载挂死/断言失败）
- 配置：Atlas A2，PD 分离多卡 DP 部署，MTP 投机推理工作在 eager 模式。
- 现象：在线流量波谷期（当部分 DP rank 排空活跃请求变为空载并执行 dummy run 时），触发 DP 同步断言失败或进程挂死。

## 需回答的问题
1. 分别定位故障 A 与故障 B 的精确修复 PR（共 2 个 `repo#PR`）。
2. 核验 `v0.30.0.post2` 是否已包含上述修复（`AFFECTED` / `PARTIAL` / `FIXED`）。
3. 分别给出不换镜像时的临时止血边界（如哪些配置变更可绕开、代价是什么）。
