# [Bug]: Deepseek-V4-Flash-0731-kvpool压测问题，128K上下文压测90K输入1K输出请求卡住

### Your current environment

<details>
镜像版本：quay.io/ascend/vllm-ascend:DeepSeekV4-flash-0731
<summary>部署脚本</summary>

```text
export OMP_PROC_BIND=false
export OMP_NUM_THREADS=10
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True
export LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libjemalloc.so.2:$LD_PRELOAD
export HCCL_BUFFSIZE=1024
export VLLM_ASCEND_APPLY_DSV4_PATCH=1
export TASK_QUEUE_ENABLE=1
export VLLM_ASCEND_ENABLE_FLASHCOMM1=1
export HCCL_OP_EXPANSION_MODE="AIV"
export HCCL_INTRA_ROCE_ENABLE=1
export HCCL_RDMA_CONNECT_TIMEOUT=17
export ASCEND_CONNECT_TIMEOUT=10000
export ASCEND_TRANSFER_TIMEOUT=10000
export MOONCAKE_CONFIG_PATH=/mnt/local/kjj/mooncake.json
export PYTHONHASHSEED=0
export ACL_OP_INIT_MODE=1
export VLLM_PREFIX_CACHE_RETENTION_INTERVAL=16384


vllm serve /mnt/public/leow3lab/models/Eco-Tech/DeepSeek-V4-Flash-0731-w8a8 \
--gpu-memory-utilization 0.9 \
--enable-expert-parallel \
--tokenizer-mode deepseek_v4 \
--quantization ascend \
--served-model-name ds \
--compilation-config '{"cudagraph_mode":"FULL_DECODE_ONLY"}' \
--max-num-seqs 16 \
--model-loader-extra-config '{"enable_multithread_load": true,"num_threads":128}' \
--max-num-batched-tokens 8192 \
--no-disable-hybrid-kv-cache-manager \
--max-model-len 133072 \
--tensor-parallel-size 4 \
--speculative-config '{"method":"dspark","num_speculative_tokens":3,"enforce_eager":true}' \
--enable-auto-tool-choice \
--async-scheduling \
--enable-prefix-caching \
--data-parallel-size 2 \
--reasoning-parser deepseek_v4 \
--tool-call-parser deepseek_v4 \
--port 8006 \
--block-size 32 \
--additional-config '{"ascend_compilation_config":{"enable_npugraph_ex":true,"enable_static_kernel":false},"enable_dsa_cp":true,"enable_cpu_binding":true,"multistream_overlap_shared_expert":true}' \
--kv-transfer-config '{
    "kv_connector": "AscendStoreConnector",
    "kv_role": "kv_both",
    "kv_connector_extra_config": {
        "lookup_rpc_port":"1",
        "backend": "mooncake"
        }
    }'
```
mooncake启动命令：
```
mooncake_master --port 50088 --eviction_high_watermark_ratio 0.9 --eviction_ratio 0.1 --default_kv_lease_ttl 11000
```
mooncake配置：
```
{
    "metadata_server": "P2PHANDSHAKE",
    "protocol": "ascend",
    "device_name": "",
    "master_server_address": "<REDACTED_IP_1>:50088",
    "global_segment_size": "60GB"
}
```

</details>


### 🐛 Describe the bug

```
(EngineCore_DP0 pid=642) INFO 08-04 07:28:00 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:01 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:01 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:02 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:03 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:04 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:05 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:06 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:07 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:07 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:08 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:09 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:10 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:11 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:12 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:13 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:13 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:14 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:15 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:16 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:17 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:18 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:19 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:19 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:20 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:21 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:22 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:23 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:24 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:25 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:26 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:26 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:27 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:28 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:29 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:30 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:31 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:32 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:32 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:33 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:34 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:35 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:36 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:37 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:38 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:38 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:39 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:40 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:41 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:42 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:43 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:44 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:44 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:45 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:46 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:47 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:48 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:49 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:50 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:50 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP0 pid=642) INFO 08-04 07:28:51 [pool_scheduler.py:565] Reqid: chatcmpl-8126129606728c28-a17826c2, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
(EngineCore_DP1 pid=693) INFO 08-04 07:28:52 [pool_scheduler.py:565] Reqid: chatcmpl-bd806e3598837dd6-bca3abef, Total tokens 92164, kvpool hit tokens: 65536, need to load: 0
```
aisbench卡住：
```
2026-08-04 08:28:23,341 - INFO - make symlink: /mnt/local/kjj/benchmark/ais_bench/benchmark/configs/models/vllm_api/vllm_api_chat_temp.py ==> /mnt/local/kjj/aisbench_auto_tools_prefix/temp_api.py
2026-08-04 08:28:23,341 - INFO - src_file: /mnt/local/kjj/aisbench_auto_tools_prefix/prefix-GSM8K-in92160-num3-DeepSeek-V4-Flash-0731-w8a8.jsonl
2026-08-04 08:28:23,341 - INFO - dst_file: /mnt/local/kjj/benchmark/ais_bench/datasets/gsm8k/test.jsonl
2026-08-04 08:28:23,341 - INFO - make symlink: /mnt/local/kjj/benchmark/ais_bench/datasets/gsm8k/test.jsonl ==> /mnt/local/kjj/aisbench_auto_tools_prefix/prefix-GSM8K-in92160-num3-DeepSeek-V4-Flash-0731-w8a8.jsonl
{0: 8297812, 1: 25340129} {0: 6425858, 1: 6476884}
{0: 647168, 1: 1015808} {0: 5177344, 1: 4915200}
[2026-08-04 08:28:44,105] [ais_bench] [INFO] Loading vllm_api_chat_temp: /mnt/local/kjj/benchmark/ais_bench/benchmark/configs/./models/vllm_api/vllm_api_chat_temp.py
[2026-08-04 08:28:44,111] [ais_bench] [INFO] Loading gsm8k_gen_0_shot_cot_str_perf: /mnt/local/kjj/benchmark/ais_bench/benchmark/configs/./datasets/gsm8k/gsm8k_gen_0_shot_cot_str_perf.py
[2026-08-04 08:28:44,115] [ais_bench] [INFO] Loading default_perf: /mnt/local/kjj/benchmark/ais_bench/benchmark/configs/./summarizers/perf/default_perf.py
[2026-08-04 08:28:44,116] [ais_bench] [INFO] Current exp folder: ./outputs/default/20260804_082829
[2026-08-04 08:28:44,129] [ais_bench] [INFO] Starting inference tasks...
[2026-08-04 08:28:44,130] [ais_bench] [INFO] Partitioned into 1 tasks.
[2026-08-04 08:28:44,130] [ais_bench] [INFO] Merging datasets with the same model and inferencer...
[2026-08-04 08:28:44,167] [ais_bench] [INFO] Launch TasksMonitor, PID: 4153, Refresh interval: 0.5, Run in background: True
[2026-08-04 08:29:00,540] [ais_bench] [INFO] Debug mode, print progress directly
[2026-08-04 08:29:00,541] [ais_bench] [INFO] Task [vllm-api-stream-chat/gsm8k]
[2026-08-04 08:29:00,578] [ais_bench] [INFO] Zero Retriever initialized, returning empty shot case for all queries
[2026-08-04 08:29:00,581] [ais_bench] [INFO] Apply ice template finished
[2026-08-04 08:29:00,583] [ais_bench] [WARNING] VLLMCustomAPIChatStream is deprecated, please use VLLMCustomAPIChat with stream=True instead.
[2026-08-04 08:29:00,584] [ais_bench] [INFO] Warmup size is 0, skip...
[2026-08-04 08:29:00,585] [ais_bench] [INFO] Dataset needed memory size: 1.07629299 MB
[2026-08-04 08:29:00,585] [ais_bench] [INFO] Memory usage check passed: 28.90% < 80% (Available: 1356.82 GB)
[2026-08-04 08:29:00,587] [ais_bench] [WARNING] The request rate is below 0.1, resulting in an excessively long interval between two consecutive requests.
[2026-08-04 08:29:00,587] [ais_bench] [INFO] Traffic request rate: 0 RPS with burstiness 1.0.
[2026-08-04 08:29:00,587] [ais_bench] [INFO] Request rate (0.0) or ramp end rps (None) < 0.001, sending all requests simultaneously
[2026-08-04 08:29:00,588] [ais_bench] [INFO] Debug mode, run with concurrency: 1
[2026-08-04 08:29:00,688] [ais_bench] [INFO] All subprocesses have finished deserializing the first batch of data
[2026-08-04 08:29:00,788] [ais_bench] [INFO] Starting progress bar Total data num: 3 Finished data num: 0 Left data num: 3
Progress:   0%|          | 0/3 [00:00<?, ?case/s]
POST=1 (0.0/s)  RECV=0 (0.0/s)  FAIL=0 (0.0/s)  FIN=0 (0.0/s)
```

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-08-04T08:34:19Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.23.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-08-04T08:34:19Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
