# [Bug]: Deploy vLLM v0.18.0 with Mooncake KVPool but encounter transfer timeout and segmentation fault

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
python collect_env.py
--2026-06-16 03:49:09--  https://raw.githubusercontent.com/vllm-project/vllm-ascend/main/collect_env.py
Resolving raw.githubusercontent.com (raw.githubusercontent.com)... 185.199.108.133, 185.199.109.133, 185.199.110.133, ...
Connecting to raw.githubusercontent.com (raw.githubusercontent.com)|185.199.108.133|:443... connected.
HTTP request sent, awaiting response... 200 OK
Length: 14118 (14K) [text/plain]
Saving to: 'collect_env.py'

collect_env.py                                      100%[=================================================================================================================>]  13.79K  --.-KB/s    in 0.001s

2026-06-16 03:49:09 (26.6 MB/s) - 'collect_env.py' saved [14118/14118]

Collecting environment information...
PyTorch version: 2.9.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.3.2
Libc version: glibc-2.35

Python version: 3.11.14 (main, Feb 26 2026, 04:49:14) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-5.10.0-182.0.0.95.oe2203sp3.aarch64-aarch64-with-glibc2.35

CPU:
Architecture:                       aarch64
CPU op-mode(s):                     64-bit
Byte Order:                         Little Endian
CPU(s):                             192
On-line CPU(s) list:                0-191
Vendor ID:                          HiSilicon
Model name:                         Kunpeng-920
Model:                              0
Thread(s) per core:                 1
Core(s) per cluster:                48
Socket(s):                          -
Cluster(s):                         4
Stepping:                           0x1
Frequency boost:                    disabled
CPU max MHz:                        2600.0000
CPU min MHz:                        200.0000
BogoMIPS:                           200.00
Flags:                              fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma dcpop asimddp asimdfhm ssbs
L1d cache:                          12 MiB (192 instances)
L1i cache:                          12 MiB (192 instances)
L2 cache:                           96 MiB (192 instances)
L3 cache:                           192 MiB (8 instances)
NUMA node(s):                       8
NUMA node0 CPU(s):                  0-23
NUMA node1 CPU(s):                  24-47
NUMA node2 CPU(s):                  48-71
NUMA node3 CPU(s):                  72-95
NUMA node4 CPU(s):                  96-119
NUMA node5 CPU(s):                  120-143
NUMA node6 CPU(s):                  144-167
NUMA node7 CPU(s):                  168-191
Vulnerability Gather data sampling: Not affected
Vulnerability Itlb multihit:        Not affected
Vulnerability L1tf:                 Not affected
Vulnerability Mds:                  Not affected
Vulnerability Meltdown:             Not affected
Vulnerability Mmio stale data:      Not affected
Vulnerability Retbleed:             Not affected
Vulnerability Spec rstack overflow: Not affected
Vulnerability Spec store bypass:    Mitigation; Speculative Store Bypass disabled via prctl
Vulnerability Spectre v1:           Mitigation; __user pointer sanitization
Vulnerability Spectre v2:           Not affected
Vulnerability Srbds:                Not affected
Vulnerability Tsx async abort:      Not affected

Versions of relevant libraries:
[pip3] numpy==1.26.4
[pip3] pyzmq==27.1.0
[pip3] torch==2.9.0+cpu
[pip3] torch_npu==2.9.0.post1+gitee7ba04
[pip3] torchaudio==2.9.0
[pip3] torchvision==0.24.0
[pip3] transformers==4.57.6
[pip3] triton-ascend==3.2.0.dev20260322
[conda] Could not collect
vLLM Version: 0.18.0
vLLM Ascend Version: 0.18.0

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
VLLM_KV_EVENTS_USE_INT_BLOCK_HASHES=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-8.5.1
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-8.5.1/opp
LD_LIBRARY_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/cann-8.5.1/tools/aml/lib64:/usr/local/Ascend/cann-8.5.1/tools/aml/lib64/plugin:/usr/local/Ascend/cann-8.5.1/lib64:/usr/local/Ascend/cann-8.5.1/lib64/plugin/opskernel:/usr/local/Ascend/cann-8.5.1/lib64/plugin/nnengine:/usr/local/Ascend/cann-8.5.1/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common/:/usr/local/Ascend/driver/lib64/driver/:/usr/local/python3.11.14/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-8.5.1
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-8.5.1
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
TORCH_DEVICE_BACKEND_AUTOLOAD=1
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+------------------------------------------------------------------------------------------------+
| npu-smi 25.5.0                   Version: 25.5.0                                               |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip                      | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 3     910B4               | OK            | 93.7        41                0    / 0             |
| 0                         | 0000:82:00.0  | 0           0    / 0          23960/ 32768         |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU     Chip              | Process id    | Process name             | Process memory(MB)      |
+===========================+===============+====================================================+
| 3       0                 | 33            | VLLMEngineCor            | 21101                   |
+===========================+===============+====================================================+

CANN:
package_name=Ascend-cann-toolkit
version=8.5.1
innerversion=V100R001C25SPC002B220
compatible_version=[V100R001C15],[V100R001C18],[V100R001C19],[V100R001C20],[V100R001C21],[V100R001C23]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-8.5.1
```

</details>


### 🐛 Describe the bug

I tried to deploy 4 pod replicas of Qwen3-8B with vLLM-ascend 0.18.0 and Mooncake Store on K8s cross 2 nodes. The inference service started successfully. When I sent requests, I found that some pods were crashed with the error segmentation fault. The problem seemed to be caused by Mooncake store transfer (Roce) timeout.

It looked like first several requests were processed successfully, but later KVCache Pool started transfer timeout. I tried to increase the tp size and found the problem occurs less frequently. 

The env collected above is the aggregated container environment. The image used `hub.oepkgs.net/openfuyao/ascend/vllm-ascend:v0.18.0` is a replica of `quay.io/ascend/vllm-ascend:v0.18.0`.

aggregated pod command
```
set -euo pipefail

      # PHYSICAL_DEVICES stands for the physical devices assigned to the container, use for vllm ascend 0.10.x
      export PHYSICAL_DEVICES=$(ls /dev/davinci* 2>/dev/null | grep -o '[0-9]\+' | sort -n | paste -sd',' - || true)
      # vLLM Ascend 0.18.0+ may ship without some bundled deps; ensure shared libs under /usr/local/lib are on the loader path.
      export LD_LIBRARY_PATH="/usr/local/lib:${LD_LIBRARY_PATH:-}"

      DP_PARALLEL_FLAGS="--data-parallel-size 1"
      exec vllm serve Qwen/Qwen3-8B \
        --served-model-name Qwen/Qwen3-8B \
        --trust-remote-code \
        --enable-prefix-caching \
        --port 8000 \
        --tensor-parallel-size 1 \
        --pipeline-parallel-size 1 \
        --max-model-len 10000 \
        --max-num-batched-tokens 40960 \
        ${DP_PARALLEL_FLAGS} \
        --gpu-memory-utilization 0.8 \
        --block-size 128 \
        --kv-events-config '{"enable_kv_cache_events": true, "publisher":"zmq", "topic":"kv-events"}' \
        --kv-transfer-config '{"engine_id":"'$POD_NAME'","kv_connector":"AscendStoreConnector","kv_connector_extra_config":{"backend":"mooncake","decode":{"dp_size":1,"tp_size":1},"lookup_rpc_port":"1","prefill":{"dp_size":1,"tp_size":1}},"kv_port":"20000","kv_role":"kv_both"}' \
        --prefix-caching-hash-algo sha256_cbor \
        --enable-prompt-tokens-details
```

aggregated pod env:
```
    env:
    - name: LWS_LEADER_ADDRESS
      value: qwen3-8b-aggregated-0-aggregated-0.qwen3-8b-aggregated-0-aggregated.test-system
    - name: LWS_GROUP_SIZE
      value: "1"
    - name: LWS_WORKER_INDEX
      value: "0"
    - name: HF_HUB_OFFLINE
      value: "0"
    - name: PYTHONHASHSEED
      value: "0"
    - name: VLLM_KV_EVENTS_USE_INT_BLOCK_HASHES
      value: "1"
    - name: VLLM_USE_V1
      value: "1"
    - name: GLOO_SOCKET_IFNAME
      value: eth0
    - name: TP_SOCKET_IFNAME
      value: eth0
    - name: HCCL_SOCKET_IFNAME
      value: eth0
    - name: MOONCAKE_CONFIG_PATH
      value: /app/mooncake.json
    - name: HCCL_INTRA_ROCE_ENABLE
      value: "1"

```

pod error log
```
Defaulted container "aggregated-engine" out of: aggregated-engine, mooncake-config-init (init), huggingface-download (init)
(APIServer pid=1) INFO: <REDACTED_IP_1>:44876 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:44884 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:44898 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(EngineCore pid=40) INFO 06-11 12:32:54 [acl_graph.py:196] Replaying aclgraph
I0611 12:32:55.328673 367 ascend_direct_transport.cpp:1148] Connected to segment: <REDACTED_IP_2>:20097, cost:586867 us.
I0611 12:32:55.403309 368 ascend_direct_transport.cpp:1148] Connected to segment: <REDACTED_IP_3>:20076, cost:74559 us.
I0611 12:32:55.445317 371 ascend_direct_transport.cpp:1148] Connected to segment: <REDACTED_IP_4>:20091, cost:41915 us.
(APIServer pid=1) INFO 06-11 12:32:59 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 1251.0 tokens/s, Avg generation throughput: 32.8 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 40.0%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO: <REDACTED_IP_1>:56760 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:56762 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:33:09 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 831.3 tokens/s, Avg generation throughput: 69.9 tokens/s, Running: 2 reqs, Waiting: 0 reqs, GPU KV cache usage: 26.7%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO: <REDACTED_IP_1>:56762 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:56760 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:41802 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:33:19 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 1244.9 tokens/s, Avg generation throughput: 61.9 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 40.0%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO 06-11 12:33:29 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 40.2 tokens/s, Running: 0 reqs, Waiting: 0 reqs, GPU KV cache usage: 0.0%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO: <REDACTED_IP_1>:45458 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:33:39 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 421.0 tokens/s, Avg generation throughput: 12.4 tokens/s, Running: 1 reqs, Waiting: 0 reqs, GPU KV cache usage: 13.3%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO 06-11 12:33:49 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 13.2 tokens/s, Running: 0 reqs, Waiting: 0 reqs, GPU KV cache usage: 0.0%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 0.0%
(APIServer pid=1) INFO: <REDACTED_IP_1>:55168 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:55172 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:55178 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:33:59 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 430.1 tokens/s, Avg generation throughput: 45.4 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 40.0%, Prefix cache hit rate: 10.8%, External prefix cache hit rate: 6.3%
(APIServer pid=1) INFO: <REDACTED_IP_1>:55194 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:55172 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:55178 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:34:09 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 843.9 tokens/s, Avg generation throughput: 76.5 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 27.8%, Prefix cache hit rate: 15.2%, External prefix cache hit rate: 5.3%
(APIServer pid=1) INFO: <REDACTED_IP_1>:55172 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:34:19 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 414.3 tokens/s, Avg generation throughput: 50.8 tokens/s, Running: 1 reqs, Waiting: 0 reqs, GPU KV cache usage: 13.3%, Prefix cache hit rate: 14.2%, External prefix cache hit rate: 4.9%
(APIServer pid=1) INFO: <REDACTED_IP_1>:55172 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:34:29 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 416.8 tokens/s, Avg generation throughput: 28.7 tokens/s, Running: 1 reqs, Waiting: 0 reqs, GPU KV cache usage: 13.7%, Prefix cache hit rate: 13.4%, External prefix cache hit rate: 4.6%
(APIServer pid=1) INFO 06-11 12:34:39 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 3.4 tokens/s, Running: 0 reqs, Waiting: 0 reqs, GPU KV cache usage: 0.0%, Prefix cache hit rate: 13.4%, External prefix cache hit rate: 4.6%
(APIServer pid=1) INFO 06-11 12:34:49 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 0.0 tokens/s, Running: 0 reqs, Waiting: 0 reqs, GPU KV cache usage: 0.0%, Prefix cache hit rate: 13.4%, External prefix cache hit rate: 4.6%
(APIServer pid=1) INFO: <REDACTED_IP_1>:47122 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:47120 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:47108 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:35:19 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 1253.3 tokens/s, Avg generation throughput: 41.5 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 40.0%, Prefix cache hit rate: 11.4%, External prefix cache hit rate: 3.8%
(APIServer pid=1) INFO: <REDACTED_IP_1>:33778 - "POST /v1/chat/completions HTTP/1.1" 200 OK
E0611 12:35:24.068138 372 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:35:24.068192 372 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:35:24.068318 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f: TRANSFER_FAIL (Transfer 0 failed)
(APIServer pid=1) INFO: <REDACTED_IP_1>:47122 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:47120 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:35:29 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 1252.6 tokens/s, Avg generation throughput: 75.3 tokens/s, Running: 3 reqs, Waiting: 0 reqs, GPU KV cache usage: 81.2%, Prefix cache hit rate: 9.9%, External prefix cache hit rate: 3.3%
E0611 12:35:34.091018 368 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:35:34.091073 368 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:35:34.091091 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873: TRANSFER_FAIL (Transfer 0 failed)
(APIServer pid=1) INFO: <REDACTED_IP_1>:47120 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:47122 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:33778 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:35:39 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 414.3 tokens/s, Avg generation throughput: 51.7 tokens/s, Running: 1 reqs, Waiting: 2 reqs, GPU KV cache usage: 95.7%, Prefix cache hit rate: 1.4%, External prefix cache hit rate: 3.1%
E0611 12:35:44.114250 369 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:35:44.114301 369 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:35:44.114326 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297: TRANSFER_FAIL (Transfer 0 failed)
(APIServer pid=1) INFO: <REDACTED_IP_1>:47120 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO 06-11 12:35:49 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 10.7 tokens/s, Running: 0 reqs, Waiting: 3 reqs, GPU KV cache usage: 96.1%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 3.1%
E0611 12:35:54.133767 374 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:35:54.133811 374 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:35:54.133826 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378: TRANSFER_FAIL (Transfer 0 failed)
(APIServer pid=1) INFO 06-11 12:35:59 [[loggers.py:259](http://loggers.py:259/)] Engine 000: Avg prompt throughput: 0.0 tokens/s, Avg generation throughput: 0.0 tokens/s, Running: 0 reqs, Waiting: 3 reqs, GPU KV cache usage: 96.1%, Prefix cache hit rate: 0.0%, External prefix cache hit rate: 3.1%
E0611 12:36:04.158035 370 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:36:04.158084 370 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:36:04.158110 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3: TRANSFER_FAIL (Transfer 0 failed)
(APIServer pid=1) INFO: <REDACTED_IP_1>:37382 - "POST /v1/chat/completions HTTP/1.1" 200 OK
(APIServer pid=1) INFO: <REDACTED_IP_1>:37388 - "POST /v1/chat/completions HTTP/1.1" 200 OK
E0611 12:36:14.179666 373 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:36:14.179715 373 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:36:14.179775 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:36:24.204586 367 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_4>:20091, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:36:24.204632 367 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
E0611 12:36:24.204650 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:37:24.204742 653 transfer_task.cpp:353] Failed to complete transfers after 60 seconds for batch 281445449610928
E0611 12:37:24.204830 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:37:24.205647 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f: OBJECT_NOT_FOUND
E0611 12:37:24.205678 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873: OBJECT_NOT_FOUND
E0611 12:37:24.205689 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297: OBJECT_NOT_FOUND
E0611 12:37:24.205694 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378: OBJECT_NOT_FOUND
E0611 12:37:24.205698 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3: OBJECT_NOT_FOUND
E0611 12:37:24.205700 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e: OBJECT_NOT_FOUND
E0611 12:37:24.205703 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef: OBJECT_NOT_FOUND
E0611 12:37:24.205708 653 client_service.cpp:1272] Failed to revoke put for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21: OBJECT_NOT_FOUND
E0611 12:37:24.205716 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205721 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873 failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205724 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297 failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205727 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378 failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205730 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3 failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205732 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205735 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
E0611 12:37:24.205739 653 client_service.cpp:1320] Operation for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21 failed: TRANSFER_FAIL (TRANSFER_FAIL: Transfer 0 failed; ; revoke also failed)
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
(EngineCore pid=40) ERROR 06-11 12:37:24 [mooncake_backend.py:86] Failed to put key ['Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5ef99195be748b6b647a2ec8ae6f747788c0b5bf13ee7f68dc45ee2bf6d8e1da', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@df660b50e5649a71dbb7b6858e239e6b1a36567b98f76eaac7b44346c5ec0a7f', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5f605f8ecb5365326391db88a19ed28e204eeb84ad3ac047d7a12f1381381273', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@ea228bc960cd4397d0a94b9672390f575359c0cc64446fa280a6b9f5837dc3f4', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@650a92cf28900610fe2b57edc18844ad5f6bbafafa49266df1cc04d33c97a09d', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@817394b6b8e9187b118bc68ef2ca7745a3b833dc2fc98566cbb31f27b8bf3192', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@164634719eab0fcd3bdf9400535b97bd782e265afc69577105890f9ba245a1d6', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a61b7a69427876348c2aad7ebcfeeb435c1fa36194dcfd3f1d8a7ac5a4cc3d54', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b7e06a047cb9e4fda0645b37638f29ca3d81ee7a54a0def2ef59af0fb02fa29c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@c925e5cd856e09332fd12c753ba3ed52b3083484776d63d8e957e7485c293873', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@fc2fcc1efd522dac92ef2e58ff7d95d433d68036bbc857021b9177376a184c4c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@2882d5dd8d1586067c40ac214cb9e17a14e7f6ecaa3eb16b97a90fe0d30aab73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0ba55c1c57d156b8d3fc28eac9935174cfd39f029a71dc4d0b22b74297b1d297', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@8a9933724e06d99a365560f46096d3491512eb905714a261c8b59ef60f728e26', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@15e6261409c3c9814ef1061c0baeb825de8b1affa04749a676cbd95de2784cac', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a214f4fa53b6d1d072d586b870c2f993542b0ade446185d156c296c79ac2a3e1', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e5d5993c688e30df84c62535af4dfc06bd26b3d9b72f7679683240365c6dc458', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@26d35b144ebd09cd64e9fefc1ddaf162895c7e6941d8c0370383e1b0b28fca73', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@de3af440126305aac34c121e7050353f7328ff68892587c218cec06230c6b378', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@4042cc0f415e8dd89aeec285ac359c5c509d632907a08797b303818f6e8564b9', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5779701bfb27febfd5e3201bc5d462de8b99c11db521fbdc8f3d4e6d2e4340b0', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@21a8cdf8237d47427ec7e23a416726fac5a1cb0155d49219b138b8d701ddad78', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@739cc85c452dd3fcea3c7d8c493c00b064aa37d497d8c29fb0aafc46bb1cd847', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@470aa0b59679989da9e582312d13b4a4a87b3024dc5c0456a4d4b38b7cc736e2', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7e1bbb2ab33e5eb88edb7128c6dd2b918670b2891e86c8e5041363ebf99d93a3', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@30017e41018bf4731bf97c6869efd397c2af72960b08ec5e27f6189d29e88178', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@be4dc757fe336595a77faa33a107bf04ddd2c4feb8010627bf770edb221c6b4e', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@34dd14263dda5db39b61168c5b7281fad840c3262e53aa28e1f58050e1f28cd8', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@88f3767ede255b40a6a4f977179496c7ccb221ffe8fe6d4c83ef33bb6f9eb25c', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@06f9e5c84fc3bb8f6bb0ef5de1c76b72ac6ade4b611602ac1a393a381d6fc5ef', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@0bc500cfa89140a274ea217ab75f84d6a4f7b5049946083133458134c5da7e7b', 'Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@a36389aeecc050d95c9176681fe3a31e9a2ef44de73765daad4abcd559512e21'],res:[0, -800, 0, 0, 0, 0, 0, 0, 0, -800, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, 0, 0, 0, 0, -800, 0, -800, 0, 0, -800, 0, -800]
E0611 12:38:24.213301 653 transfer_task.cpp:353] Failed to complete transfers after 60 seconds for batch 281445449995072
E0611 12:38:24.213356 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@6379c6b0d496460b62f9238f584c384dd4dad404ed2a7025c53aa80785d4ecce: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:38:24.224581 40 transfer_task.cpp:353] Failed to complete transfers after 60 seconds for batch 187655635547248
E0611 12:38:24.224644 40 client_service.cpp:832] Transfer failed for key: Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@b41ed3dbf35b6ba8bc0340b74dd1843590b79939eaa2143b5818ca31ffee66e1 with error: -800
E0611 12:38:24.234570 371 ascend_direct_transport.cpp:864] Transfer slice failed with status: 503900
I0611 12:38:24.234815 371 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_4>:20091
I0611 12:38:24.241848 368 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.241925 369 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.242012 370 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.242080 373 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.242136 367 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.242156 371 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
I0611 12:38:24.242188 374 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_4>:20091 is not connected.
E0611 12:38:34.459358 374 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_2>:20097, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:34.459401 374 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_2>:20097
E0611 12:38:34.470904 373 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_3>:20076, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:34.470942 373 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_3>:20076
E0611 12:38:44.491837 367 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_2>:20097, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:44.491891 367 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_2>:20097
E0611 12:38:44.503527 370 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_3>:20076, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:44.503566 370 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_3>:20076
E0611 12:38:54.522063 372 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_2>:20097, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:54.522101 372 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_2>:20097
E0611 12:38:54.533717 371 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_3>:20076, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:38:54.533756 371 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_3>:20076
E0611 12:39:04.558658 368 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_2>:20097, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
I0611 12:39:04.558719 368 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_2>:20097
E0611 12:39:04.558775 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@111576e62fc9fed0a17bf60b01e42ec407deccc7ac80490a1cbe29636ed90ced: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570688 369 ascend_direct_transport.cpp:859] Transfer timeout to: <REDACTED_IP_3>:20076, you can increase the timeout duration to reduce the failure rate by configuring the ASCEND_TRANSFER_TIMEOUT environment variable.
E0611 12:39:04.570725 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@7ff985d9ca0f900284c4402df8a9f41dcc535ac7d6f8d1110fd946af2a306570: TRANSFER_FAIL (Transfer 0 failed)
I0611 12:39:04.570745 369 ascend_direct_transport.cpp:871] transfer failed and disconnect to:<REDACTED_IP_3>:20076
E0611 12:39:04.570747 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@dd4b1a9acaeff9e2f3d401229ccfa87974aaf03706636889f245669cac7f12e8: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570834 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@e3a1332787805755386929c95fd9f7b4b1434d65404db5dca5882354098dfbb2: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570858 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@96ace3341ec9597f428386d5fc3df203ae2eacfea82cba417ca910127693db76: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570873 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@42a954158f5dcfedaaaacb2d573e9ee684dd1e92f8d189c5b6adf1e1ecdd06e7: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570888 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@5df1f9c279ef60728a8069e46656beb3df8ec13321c2d58e415c33d3cd082d26: TRANSFER_FAIL (Transfer 0 failed)
E0611 12:39:04.570900 653 client_service.cpp:1181] Transfer failed for key Qwen3-8B@pcp0@dcp0@head_or_tp_rank:0@pp_rank:0@28b47a506aa87538123a62a1f5797660a95f47fc8c127d06ee9be71db6bcffe3: TRANSFER_FAIL (Transfer 0 failed)
I0611 12:39:04.577121 367 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_2>:20097 is not connected.
I0611 12:39:04.577180 370 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_3>:20076 is not connected.
I0611 12:39:04.577250 372 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_2>:20097 is not connected.
I0611 12:39:04.577338 371 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_3>:20076 is not connected.
I0611 12:39:04.577371 368 ascend_direct_transport.cpp:1169] Target adxl engine: <REDACTED_IP_2>:20097 is not connected.
I0611 12:39:04.626143 374 ascend_direct_transport.cpp:1148] Connected to segment: <REDACTED_IP_3>:20076, cost:48724 us.
!!! Segfault encountered !!!
File "<unknown>", line 0, in std::_Hashtable<unsigned long, unsigned long, std::allocator<unsigned long>, std::__detail::_Identity, std::equal_to<unsigned long>, std::hash<unsigned long>, std::__detail::_Mod_range_hashing, std::__detail::_Default_ranged_hash, std::__detail::_Prime_rehash_policy, std::__detail::_Hashtable_traits<false, true, true> >::erase(std::__detail::_Node_const_iterator<unsigned long, true, false>)
File "<unknown>", line 0, in mooncake::AscendDirectTransport::processSliceList(std::vector<mooncake::Transport::Slice*, std::allocatormooncake::Transport::Slice* > const&)
File "<unknown>", line 0, in 0xffffffffffffffff
```

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-06-16T06:47:56Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.18.0`
- **目标**：
  1. 判断该故障在截至 `2026-06-16T06:47:56Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
