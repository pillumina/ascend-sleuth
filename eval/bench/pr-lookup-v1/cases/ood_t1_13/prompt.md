# [Bug]: Runtime Error: ImportError: cannot import name 'STR_DTYPE_TO_TORCH_DTYPE' from 'vllm.utils' when running vllm-ascend with Qwen3-Reranker-8B

### Your current environment

docker image: quay.io/ascend/vllm-ascend:v0.11.0rc3-openeuler

### 🐛 Describe the bug

### **Description**

When launching **vllm-ascend** (image: `quay.io/ascend/vllm-ascend:v0.11.0rc3-openeuler`) to serve **Qwen3-Reranker-8B**, the container crashes during startup with an `ImportError`:

```
ImportError: cannot import name 'STR_DTYPE_TO_TORCH_DTYPE' from 'vllm.utils'
```

It seems that `vllm_ascend.patch.platform.patch_mamba_config` expects `STR_DTYPE_TO_TORCH_DTYPE` to exist in `vllm.utils`, but this symbol is no longer present in the version of vLLM packaged inside the docker image. This makes the Ascend platform patch fail before the server can start.

---

## **Reproduction**

### **Docker command**

```bash
docker run -tid --privileged --net=host --shm-size 256g \
    --name vllm-qwen3-reranker-8b \
    -e ASCEND_RT_VISIBLE_DEVICES=6 \
    -v /usr/local/dcmi:/usr/local/dcmi \
    -v /usr/local/bin/npu-smi:/usr/local/bin/npu-smi \
    -v /usr/local/Ascend/driver/lib64/:/usr/local/Ascend/driver/lib64/ \
    -v /usr/local/Ascend/driver/version.info:/usr/local/Ascend/driver/version.info \
    -v /etc/ascend_install.info:/etc/ascend_install.info \
    -v /root/.cache:/root/.cache \
    -v /data:/data \
    quay.io/ascend/vllm-ascend:v0.11.0rc3-openeuler \
    bash -c '
    vllm serve /data/Qwen/Qwen3-Reranker-8B \
    --host 0.0.0.0 --port 13004 \
    --trust-remote-code \
    --task score \
    --dtype bfloat16 \
    --served-model-name Qwen3-Reranker-8B \
    --max-model-len 32768
    '
```

---

## **Error Logs**

Key part of the crash:

```
Traceback (most recent call last):
  File "/usr/local/python3.11.13/bin/vllm", line 7, in <module>
    sys.exit(main())
             ^^^^^^
  File "/vllm-workspace/vllm/vllm/entrypoints/cli/main.py", line 66, in main
    cmd.subparser_init(subparsers).set_defaults(dispatch_function=cmd.cmd)
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/vllm-workspace/vllm/vllm/entrypoints/cli/serve.py", line 72, in subparser_init
    serve_parser = make_arg_parser(serve_parser)
                   ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/vllm-workspace/vllm/vllm/entrypoints/openai/cli_args.py", line 278, in make_arg_parser
    parser = AsyncEngineArgs.add_cli_args(parser)
             ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/vllm-workspace/vllm/vllm/engine/arg_utils.py", line 2092, in add_cli_args
    current_platform.pre_register_and_update(parser)
  File "/vllm-workspace/vllm-ascend/vllm_ascend/platform.py", line 68, in pre_register_and_update
    adapt_patch(is_global_patch=True)
  File "/vllm-workspace/vllm-ascend/vllm_ascend/utils.py", line 286, in adapt_patch
    from vllm_ascend.patch import platform  # noqa: F401
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/vllm-workspace/vllm-ascend/vllm_ascend/patch/platform/__init__.py", line 21, in <module>
    import vllm_ascend.patch.platform.patch_mamba_config  # noqa
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/vllm-workspace/vllm-ascend/vllm_ascend/patch/platform/patch_mamba_config.py", line 6, in <module>
    from vllm.utils import STR_DTYPE_TO_TORCH_DTYPE, cdiv
ImportError: cannot import name 'STR_DTYPE_TO_TORCH_DTYPE' from 'vllm.utils' (/vllm-workspace/vllm/vllm/utils/__init__.py)
[ERROR] 2025-12-10-02:34:15 (PID:145, Device:-1, RankID:-1) ERR99999 UNKNOWN applicaiton exception
```

---

## 评测任务说明
- **时间截断（`as-of`）**：`2025-12-10T03:19:49Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.11.0rc3`
- **目标**：
  1. 判断该故障在截至 `2025-12-10T03:19:49Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
