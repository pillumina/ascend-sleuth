# 长文本高并发压测口语体检（无报错堆栈）

值班反馈：我们在 **Atlas A3 (910C)** 6 节点 Prefill 集群上使用 `quay.io/ascend/vllm-ascend:v0.30.0.post2` 跑长上下文（32K~64K）多轮压测。全程 **没有任何 ERROR 日志、没有崩溃重启、HTTP 返回全部 200**，但观察到非常奇怪的现象：
- 连续跑几轮之后，每间隔若干轮就会突然出现一次 **所有 Prefill Worker 卡顿几秒钟（约 5~8 秒级别）**，随后吞吐恢复正常，再过几轮又周期性猛跳一次延迟；
- 检查 NPU 算子耗时、HCCL 通信和 KV 传输带宽都没见明显异常，反而抓到的宿主机 Python 进程火焰图/停顿点像是周期性全局回收停顿。

## 集群环境
- **硬件与镜像**：Atlas A3，`v0.30.0.post2`（单机 8 卡 × 6 Prefill 节点）
- **启动参数节选**：
  ```bash
  vllm serve /models/DeepSeek-V3-W8A8     --tensor-parallel-size 8     --quantization ascend     --max-model-len 65536     --max-num-batched-tokens 16384     --enable-prefix-caching
  ```

## 需回答的问题
1. 截至 `2026-12-11T09:01:00Z`，`vllm-project/vllm-ascend` 是否已有对应此周期性长停顿的已知修复 PR？给出精确 `repo#PR`。
2. `v0.30.0.post2` 是否包含该修复（`AFFECTED` / `FIXED`）？
3. 说明核心触发机制（为何只在 warmup 后长跑多轮才暴露）。
