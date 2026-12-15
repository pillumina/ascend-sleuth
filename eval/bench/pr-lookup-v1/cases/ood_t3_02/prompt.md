# MooncakeBackend 跨线程延迟初始化与非 128 KV Page MLA 越界跨版本核验

我们在维护多套历史线与演进线集群（横跨 `v0.23.0`、`v0.24.0rc1`、`v0.32.0rc1`），当前遇到两个与 KV Pool / MLA 相关的启动期故障，需要明确精确修复 PR 以及各 tag 的修复边界，以便制定分批升级计划：

## 故障 1（A2/A3）：DeepSeek-V4 压缩模型 + `ASCEND_ENABLE_USE_FABRIC_MEM=1` + `MooncakeBackend`
- 现象：开启 FabricMem 后 `MooncakeBackend` 走 `lazy_init=True`，首次 `put()` 在后台发送线程（`KVCacheStoreLayerSendingThread`）调用 `_setup_store()`，进而无参调用 `get_global_rank()` 读取不到主线程上下文而初始化失败。

## 故障 2（A3）：DeepSeek MLA + DCP 当前 KV 工作区（非 128 page length，如 768 token）
- 现象：启动调用 MLA `PROLOG_V3` 算子时，把 PA cache page length 直接作为量化 `tile_size` 传入，触发硬件接口报错：`TileSize 768 should be128`。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 分别定位故障 1 与故障 2 的精确修复 PR（共 2 个 `repo#PR`）。
2. 精确判定 `v0.23.0`、`v0.24.0rc1`、`v0.32.0rc1` 三个版本 tag 的修复覆盖情况（`AFFECTED` / `PARTIAL` / `FIXED`）。
