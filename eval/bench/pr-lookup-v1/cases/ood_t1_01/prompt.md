# [Bug]: vllm0.18.0.rc1 四机1p1d部署deepseekv32报错

### Your current environment

<details>
g8600承接现网流量会跑一段时间莫名崩溃

```text
 TraceBack (most recent call last):
       [InitOpInfoLib][InitOpKernel] Node[TransposeKvCacheByBlock]: failed to initialize unknown shape dtype and format. The input or output is input2.blockIDs.[FUNC:InitFormatAndDtypeForSingleInputAndOutput][FILE:op_kernel_info_constructor.cc][LINE:555]
       [InitOpInfoLib][InitOpKernel] Initialization of Op TransposeKvCacheByBlock with input_desc_info input2 failed.[FUNC:ParseInputAndOutputFromOpContent][FILE:op_kernel_info_constructor.cc][LINE:485]
       [InitOpInfoLib][InitOpKernel] Failed to initialize inputs and outputs for Op TransposeKvCacheByBlock.[FUNC:InitializeOpKernelInfo][FILE:op_kernel_info_constructor.cc][LINE:225]
       [GraphOpt][Init][ConstructOpKernelInfo] OpKernelInfo TransposeKvCacheByBlock initialization failed.[FUNC:ConstructOpKernelInfo][FILE:sub_op_info_store.cc][LINE:199]
       rtMemcpy execution failed, reason=the current capture mode does not support this operation[FUNC:FuncErrorReason][FILE:error_message_manage.cc][LINE:61]
       synchronized memcpy failed, kind = 1, runtime result = 107030[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]
       The error from device(chipId:2, dieId:0), serial number is 2, there is an exception of fftsplus aivector error, core id is 1, error code = 0, dump info: pc start: 0x12c0a4533780, current: 0x12c0a453708c, vec error info: 0x2118f324b1, mte error info: 0xe5030000f9, ifu error info: 0x3db0de2d7c080, ccu error info: 0x786587871743f8bf, cube error info: 0, biu error info: 0, aic error mask: 0x6500020bd00028c, para base: 0x12c1402e2c80.[FUNC:PrintCoreInfo][FILE:device_error_core_proc.cc][LINE:347]
       The extend info: errcode:(0, 0, 0) errorStr: timeout or trap error. fixp_error0 info: 0x30000f9, fixp_error1 info: 0xe5, fsmId:0, tslot:5, thread:0, ctxid:0, blk:33, sublk:0, subErrType:4.[FUNC:PrintCoreInfo][FILE:device_error_core_proc.cc][LINE:360]
       rtStreamSynchronize execution failed, reason=the model stream execute failed[FUNC:FuncErrorReason][FILE:error_message_manage.cc][LINE:61]
       synchronize stream failed, runtime result = 507011[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]
```

</details>


### 🐛 Describe the bug

vllm-ascend 0.18.0rc1 g8600 800i a2部署deepseekv3.2 ，承接现网流量会跑一段时间d节点挂死

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-04-15T08:43:23Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.17.0rc1`, `v0.18.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-04-15T08:43:23Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
