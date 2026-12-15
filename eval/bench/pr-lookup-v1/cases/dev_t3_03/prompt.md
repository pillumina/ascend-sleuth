# 三集群 PD / KV Pool / EPLB 升级前联合审计

运维团队负责维护 3 套全部锁死在 `quay.io/ascend/vllm-ascend:v0.30.0.post2` 的大规模推理集群，近期分别反馈了 3 类典型生产缺陷。请针对截至 `2026-12-11T09:01:00Z` 的 `vllm-ascend` 历史提交，逐一精准定位对应修复 PR 并确认 `v0.30.0.post2` 的受影响状态：

## 集群 1：GLM-5.3-Flash + EPLB 冗余专家部署（A3 / A5）
- 配置：`GLM-5.3-Flash (w8a8-mxfp8)` + `--enable-expert-parallel` + `--enable-eplb` + `num_redundant_experts > 0` + MTP 投机推理。
- 现象：启动后常规推理出现乱码/复读，且 MTP 接受率异常偏低；排查怀疑冗余物理专家槽位在加载权重时未被填充（保留未初始化内存）。

## 集群 2：Memcache 多副本混存（SSD + DRAM）KV Pool 集群
- 配置：`AscendStore` + `memcache_hybrid` 后端，开启 SSD + DRAM 多副本混合缓存，运行 layerwise KV Pool / DSpark prefix cache。
- 现象：尽管 DRAM 副本已有有效 GVA（`type_list=[2, 1]`，`gva_list=[0, <dram_gva>]`），但 `batch_is_readable()` 仍大量误判为 miss，导致 KV Pool 命中率暴跌。

## 集群 3：混合注意力（Hybrid Attention + Sliding Window）PD 分离集群
- 配置：非 layerwise 的 `MooncakeConnector` 执行 PD 分离传输，模型包含滑动窗口（SWA）与循环状态页（circular-buffer state pages）。
- 现象：P/D 握手阶段 cache geometry 元信息丢失，或裁剪后的滑动窗口映射到了错误的 prompt 位置，偶发传输失败或跨页写错。

## 需回答的问题
1. 分别定位集群 1、集群 2、集群 3 对应的精确修复 PR（共 3 个 `repo#PR`）。
2. 核验 `v0.30.0.post2` 是否已包含这 3 个修复（`AFFECTED` / `PARTIAL` / `FIXED`）。
