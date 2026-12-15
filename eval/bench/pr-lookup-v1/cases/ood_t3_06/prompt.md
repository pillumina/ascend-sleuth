# 图捕获静默回退 Eager 与 Sleep Mode SIGABRT 双故障值班止血

我们在 **Atlas A2/A3** 线上同时运行着横跨 `v0.27.1rc1`、`v0.30.0.post2`、`v0.34.0rc1` 的多套推理服务，现网反馈两项典型 Runtime 运维问题，请做精确 PR 归因、多版本边界核验及不换镜像规避评估：

## 问题 1：非整步长 `--max-num-seqs` 导致最大 Decode 批次静默回退 Eager
- 配置：`v0.27.1rc1`，未手动传 `cudagraph_capture_sizes`，业务为了压满显存将 `--max-num-seqs` 设为非默认步长网格值（例如 `77`）。
- 现象：服务正常启动无报错，但高并发打满 batch 到达 `77` 附近时 Decode 延迟突增，排查发现最大 Decode 批次静默回退到了 Eager 执行，未命中 FULL ACLGraph。

## 问题 2：开启 Sleep Mode（CaMem 显存卸载）在休眠态释放显存或优雅停机时进程 SIGABRT 崩溃
- 配置：开启 `--enable-sleep-mode`（使用 CaMem allocator），在引擎处于 sleep 态时触发张量释放或执行停机退出。
- 现象：底层报 `aclrtUnmapMem` 失败（ACL 错误码 `507899`），C++ 异常逃逸 Python binding 导致进程直接 `SIGABRT` 异常中止。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 分别定位问题 1 与问题 2 的精确修复 PR（共 2 个 `repo#PR`）。
2. 逐一核验 `v0.27.1rc1`、`v0.30.0.post2`、`v0.34.0rc1` 三个 tag 的覆盖状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
3. 说明问题 1 在旧镜像上是否可通过纯启动参数精确规避（如对齐 `--max-num-seqs` 或显式传 `cudagraph_capture_sizes`），而问题 2 是否必须通过代码升级/C++ 重编解决。
