# 宿主机 HDK 升级后 Engram CPU Offload 启动崩溃止血

机房昨晚将一批 **Atlas A2 (910B)** 宿主机的驱动/HDK 升级到了 **driver 26.2（配套 CANN 9.2.0 / 26.3rc HDK）**。容器镜像未做任何变更（业务分别运行在 `v0.30.0.post2` 与 `v0.34.0rc1`），但今天早上重启开启 **Engram `cpu_offload`**（`HostUvaBuffer`）的服务时，所有 rank 在加载权重之前就全部崩溃退出！

## 现场环境与报错
- **硬件与宿主机栈**：Atlas A2 (910B)，宿主机刚升级至 **HDK driver 26.2**（CANN 9.2.0）
- **容器镜像**：`v0.30.0.post2` / `v0.34.0rc1`
- **关键错误日志**：即使只申请 128 MiB 缓冲区，依然在 `HostUvaBuffer` 注册阶段报：
  ```text
  aclrtHostRegisterV2 failed with rc=107000 (ACL_ERROR_RT_PARAM_INVALID)
  ```
- 注：同配置在 **Ascend 950 (A5)** 宿主机上完全正常。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 定位修复该 A2 新版 HDK 下 `aclrtHostRegisterV2` flag 报错的精确 PR（`repo#PR`），解释为何 A5 不触发而 A2 升级 HDK 26.2 后必现。
2. 核验 `v0.30.0.post2` 与 `v0.34.0rc1` 是否包含该修复（`AFFECTED` / `FIXED`），并评估不回退 HDK 时的止血方案。
