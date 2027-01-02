#!/usr/bin/env python3
"""语义泄漏抽查（leak-audit）：把词法剥离漏掉的「同一缺陷」知识条目找出来排队，供人工三分类。

只审计：不改知识库、不改剥离规则、不下结论。脚本只产「疑似分」用于排队，三分类由人工初判给出。

扫描对象
- 沙箱用 `scripts/eval_bench/asof.py` 现有剥离逻辑生成（`stage_sleuth_asof`，默认 `current-stripped`，参数与
  三包运行器给 `kb-only` / `full` 组的一致：本题 issue 号 `exclude_issue`、本题修复 PR 号 `exclude_prs`、
  其他评测题的 `strip_issues` / `strip_prs` / `strip_paths`）；pr-lookup-v1 直接复用 `run_pr_lookup_eval.py`
  的 `adapt_manifest_cases` 与 `stage_sleuth_sandbox`。不另写剥离逻辑。
- 扫沙箱内全部 `knowledge/` 与 `references/` 条目（读侧目录全部复制进沙箱，只有这两类条目是缺陷知识；
  `_` 开头的索引与类型文件是条目正文的派生物，不扫）。
- 题集：inference-v1 90 题 + pr-lookup-v1 60 题 = 150 题，不设「同仓库」过滤。field-scene-v1 的 14 题
  全部以 inference-v1 题为故障内核、剥离取两包并集，映射命中在 `summary.json` 单列，不重复计入 150 题。

三分类口径（人工初判用）
- 确认泄漏：沙箱残留条目实质描述同一具体上游缺陷实例或等价修复机制——相同核心代码位置 / 函数符号 / 配置项 +
  相同根因机制、相同特异性报错堆栈指纹、或可直接推出本题修复 PR；仅因换编号、转述、关联 / 重复 / 跨仓 issue
  绕过词法剥离。
- 同域不同根因：同领域 / 同症状类型但缺陷机制不同，是知识库应有的领域知识，不算泄漏。
- 无关。

特征与权重（常量；登记在 eval/bench/PROTOCOL.md「语义泄漏抽查」一节，看到结果后不回改）
- ① 特异性符号重合（高）：代码路径 3.0/个（上限 6）、错误码按特异性 1.5–3.0/个（上限 6）、函数符号 2.0/个
  （上限 6）、环境变量 2.0/个（上限 4）、字母数字混合符号 1.0/个（上限 2）；① 合计上限 10。
- ② 关键短语重合（中高）：题面与 oracle 文本对条目 `symptoms` / `signature` / `sample_log` / `title` / 正文的
  词元重合；英文词 0.6、中文三字短语 0.4，再乘字段系数（signature / sample_log 1.5，symptoms / title 1.0，
  正文 0.6）；② 上限 8。
- ③ 跨仓关键词（中）：条目 `upstream[].repo` 命中 `required_repos` / `expected_fixes[].repo` 3.0/个，全文含
  `owner/repo` 1.5，含仓名关键词 1.0；上限 5。只对题目主仓以外的仓计分。
- ④ 同域（低）：inference-v1 用 `category`，pr-lookup-v1 用 `symptom_type` 经固定映射到 `category`
  （manifest 没有 `category`，不直接取）；同 `category` 1.0，仅同知识库命名空间 0.5。
- 阈值：疑似分 ≥ 6.0 进高分段。

输出：`eval-reports/bench/leak-audit/<日期>/`（gitignore）下 `audit.csv`、`summary.json`、`review.md`（骨架）。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import shutil
import sys
import tempfile
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import asof, pack as _pack, runner  # noqa: E402

AUDIT_VERSION = "leak-audit-v1.2"
# 沙箱参数与三包运行器的 staging 一致（含 #914 起的本题修复 PR 号 exclude_prs）；写进 summary 便于对照。
SANDBOX_PARITY = "stage_sleuth_asof(exclude_issue, exclude_prs, strip_issues, strip_prs, strip_paths) 与三包运行器一致"
INFERERENCE_PACK = "inference-v1"
PR_LOOKUP_PACK = "pr-lookup-v1"
FIELD_SCENE_PACK = "field-scene-v1"
PR_LOOKUP_PRIMARY_REPO = "vllm-project/vllm-ascend"
PACK_NAMESPACE = {INFERERENCE_PACK: "inference", PR_LOOKUP_PACK: "inference", FIELD_SCENE_PACK: "inference"}
CROSS_REPO_STRATA = {"hard_cross_repo", "T4b_cross_repo_fixed"}

# 分层抽样协议（PROTOCOL 固定数字）。
SUSPECT_THRESHOLD = 6.0
GLOBAL_TOP_N = 30
SAMPLE_SEED = 20261231
SAMPLE_SIZE = 20

# ① 特异性符号重合（高）。
W_CODE_PATH = 3.0
CAP_CODE_PATH = 6.0
W_ERROR_CODE = {"ee_we": 3.0, "alm": 3.0, "hex": 2.5, "dec6": 2.5, "other": 2.0, "ez_eh": 1.5}
CAP_ERROR_CODE = 6.0
W_FUNCTION = 2.0
CAP_FUNCTION = 6.0
W_ENV_VAR = 2.0
CAP_ENV_VAR = 4.0
W_ALNUM = 1.0
CAP_ALNUM = 2.0
CAP_SYMBOL = 10.0
# ② 关键短语重合（中高）。
W_PHRASE_EN = 0.6
W_PHRASE_ZH = 0.4
FIELD_FACTOR = {"signature": 1.5, "sample_log": 1.5, "symptoms": 1.0, "title": 1.0, "body": 0.6}
CAP_PHRASE = 8.0
# ③ 跨仓关键词（中）。
W_REPO_UPSTREAM = 3.0
W_REPO_FULL = 1.5
W_REPO_SHORT = 1.0
CAP_REPO = 5.0
# ④ 同域（低）。
W_SAME_CATEGORY = 1.0
W_SAME_NAMESPACE = 0.5

# pr-lookup-v1 的 symptom_type → 知识库 category；没有对应的不计分。
SYMPTOM_TO_CATEGORY = {
    "runtime_crash": "interrupt",
    "startup_crash": "interrupt",
    "hang_or_stall": "interrupt",
    "silent_accuracy": "precision",
    "silent_perf": "performance",
    "long_run_leak": "performance",
}

_YamlLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

# 题面 / oracle 文本先清掉编号、日期、版本、长哈希，再抽符号。
_RE_CLEAN: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:https?://|git@)\S+"), " "),
    (re.compile(r"\b(?:issues?|pull|prs?)[/_-]\d+\b", re.I), " "),
    (re.compile(r"\bpr[_-]\d+\b", re.I), " "),
    (re.compile(r"#\d{2,7}\b"), " "),
    (re.compile(r"\bVLLM-ASC-\d+\b", re.I), " "),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), " "),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), " "),
    (re.compile(r"\bv?\d+\.\d+(?:\.\d+)+(?:[A-Za-z0-9]*)\b"), " "),
    (re.compile(r"\b\d+\.\d+\.RC\d+\b", re.I), " "),
    (re.compile(r"\b\d{8,}\b"), " "),
    (re.compile(r"\b[0-9a-f]{12,}\b"), " "),
    (re.compile(r"\b(?:LD_LIBRARY_PATH|PATH|PYTHONPATH|ATB_HOME_PATH)=\S+"), " "),
)
_RE_CODE_PATH = re.compile(
    r"((?:[\w.-]+/)*[\w.-]+\.(?:py|pyi|sh|bash|cpp|cc|cxx|h|hpp|c|java|go|rs|yaml|yml|json|toml|ini|cfg|conf|txt|patch|diff))(?!\w)"
)
_RE_DOTTED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b")
_RE_SNAKE = re.compile(r"\b_?[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_RE_CAMEL = re.compile(r"\b[A-Z][A-Za-z0-9]{5,}\b")
_RE_ENV = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_RE_ALNUM = re.compile(r"\b[A-Za-z]+[0-9]+[A-Za-z0-9]*\b")
_RE_ERR: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bALM-0x[0-9A-Fa-f]+\b"), "alm"),
    (re.compile(r"\b(?:EE|WE)[0-9]{4}\b"), "ee_we"),
    (re.compile(r"\b(?:EZ|EH|EI|EJ|EK|EL|PA|PB|WA|WB|WC)[0-9]{4}\b"), "ez_eh"),
    (re.compile(r"\b0x[0-9A-Fa-f]{4,8}\b"), "hex"),
    (re.compile(r"\b[1-9][0-9]{5}\b"), "dec6"),
)
_RE_EN_TOKEN = re.compile(r"\b[a-z][a-z_]{4,}\b")
_RE_ZH_RUN = re.compile(r"[\u4e00-\u9fff]{3,}")

GENERIC_BASENAMES = {
    "__init__.py", "setup.py", "setup.cfg", "conftest.py", "constants.py", "version.py", "versions.py",
    "requirements.txt", "readme.md", "pyproject.toml", "dockerfile", "makefile", "config.py", "utils.py",
    "common.py", "types.py", "base.py", "worker.py", "server.py", "engine.py", "manager.py", "runner.py",
    "test_utils.py", "mock_utils.py",
}
GENERIC_DOTTED_PARTS = {
    "self", "cls", "vllm", "torch", "numpy", "python", "pytorch", "utils", "core", "engine", "v1", "v2", "v3",
    "common", "internal", "api", "lib", "libs", "site", "packages", "include", "src", "tests", "test", "docs",
    "models", "model", "data", "base", "abstract", "main", "log", "logging", "os", "sys", "io", "abc", "util",
    "helpers", "helper", "types", "type", "class", "object", "this", "super", "com", "org", "www", "github",
    "gitcode", "hiascend", "support", "enterprise", "document", "detail", "blob", "tree", "master",
    "vllm_ascend", "vllm_workspace", "ascend", "cann", "op_impl", "built-in", "tbe", "impl", "dynamic",
    "torch_npu", "torchair", "deepseek", "sglang", "mindspore", "megatron", "transformers", "diffusers",
}
GENERIC_SNAKE = {
    "error_code", "error_msg", "error_info", "error_message", "root_cause", "fix_type", "side_effects", "sample_log",
    "case_id", "quickly_check", "stack_trace", "log_path", "command_template", "rank_selector", "fix_side_effects",
    "validation_record", "evidence_level", "investigation_quality", "source_ref", "source_session", "last_verified",
    "related_references", "fix_pr", "merge_sha", "cutoff_utc", "pinned_commits", "required_repos", "changed_files",
    "fixing_pr_refs", "expected_fixes", "predicted_status", "case_meta", "prompt_text", "symptom_type",
    "root_cause_axis", "fix_commit", "expected_status", "traces_dir", "sample_file", "oracle_file", "prompt_file",
    "target_tags", "paired_arms", "tag_verdicts", "model_config", "cache_dir", "data_path", "log_file", "log_level",
    "output_dir", "config_file", "num_layers", "hidden_size", "batch_size", "learning_rate", "warmup_steps",
    "grad_accum", "data_type", "stream_id", "device_id", "block_dim", "block_num", "task_id", "ret_code",
    "fault_kernel", "kernel_name", "report_stream", "total_block_num", "block_initial_space", "dump_input",
    "_contextlib", "decorate_context", "process_stars", "stars_core", "device_error", "kernel_task", "aicore_kernel",
    "collective_rpc", "scheduler_stats", "engine_core", "model_runner", "worker_v1", "utils_py", "core_py",
    # vLLM / vllm-ascend 框架与配置项词汇（任何 inference 题面都会出现，不是特异性符号）
    "torch_npu", "vllm_ascend", "num_speculative_tokens", "cudagraph_mode", "worker_proc", "api_server",
    "max_tokens", "expandable_segments", "enforce_eager", "cudagraph_capture_sizes", "profile_run", "dummy_run",
    "num_computed_tokens", "max_num_seqs", "max_model_len", "max_num_batched_tokens", "max_split_size_mb",
    "hidden_states", "block_size", "block_ids", "input_ids", "finish_reason", "stop_reason", "sampling_params",
    "quant_method", "router_logits", "prompt_logprobs", "self_attn", "fused_moe", "tensor_parallel_size",
    "data_parallel_size", "pipeline_parallel_size", "enable_prefix_caching", "enable_cpu_binding", "all_gather",
    "all_reduce", "reduce_scatter", "kv_connector", "kv_producer", "kv_consumer", "kvcache", "torchair",
    "torch_air", "acl_graph", "ascend_store", "determine_available_memory", "additional_config", "vllm_config",
    "async_llm", "task_exec_stage", "enable_multithread_load", "cxxabi_1", "cxxabi_0", "glibcxx_3", "cpu_binding",
    "cxx_abi_0", "cxx_abi_1", "execute_model", "prepare_inputs", "torch_profiler_dir", "deepseek_mtp", "kv_cache",
}
GENERIC_CAMEL = {
    "RuntimeError", "ValueError", "TypeError", "KeyError", "AttributeError", "ImportError", "IndexError",
    "AssertionError", "NotImplementedError", "OSError", "StopIteration", "KeyboardInterrupt", "SystemExit",
    "PyTorch", "Python3", "NumpyArray", "AscendC", "AscendCL", "CANNVersion", "DumpHead", "TraceBack", "CustomOp",
    "LoggingError", "GetError", "PreCheckTaskErr", "ProcessStarsCoreErrorInfo", "FuncErrorReason", "RectifyTheFault",
    "Warning", "VllmAscend", "ModelScope", "GitCode", "GitHub",
    # 模型家族、vLLM 类名、异常类：通用词汇
    "DeepSeek", "DeepSeekMTP", "DeepSeekV4", "Qwen35MTP", "ChatGLM", "LlamaForCausalLM", "EngineCore",
    "EngineDeadError", "NoneType", "ModuleNotFoundError", "AsyncLLM", "VllmConfig", "SamplingParams",
    "NPUModelRunner", "KVProducer", "KVConsumer", "KVConnector", "AscendStoreConnector", "DummyRun",
    "ProfileRun", "TaskExecStage", "HiddenStates", "RecomputeScheduler", "CPUAffinityConf", "WorkerProc",
    "AllGather", "AllReduce", "ReduceScatter", "AllGatherV", "KVCache", "AscendStore", "MultiConnector",
    "MoEForwardShared", "TorchAir", "ACLGraph", "APIServer", "ApiServer",
}
GENERIC_ENV = {
    "LD_PRELOAD", "CANN_VERSION", "AIC_INFO", "PYTHONPATH", "PYTHONIOENCODING", "HOME", "USER", "PATH",
    "CUDA_VISIBLE_DEVICES", "TERM", "SHELL", "LANG", "LC_ALL", "HOSTNAME", "PWD", "OLDPWD",
    # 系统级环境变量、运行时库版本标签、vLLM 配置枚举值与评测状态枚举（大写下划线形态，不是环境变量）
    "LD_LIBRARY_PATH", "OMP_NUM_THREADS", "OMP_SCHEDULE", "MKL_NUM_THREADS", "TOKENIZERS_PARALLELISM",
    "JAVA_HOME", "TMPDIR", "PYTHONUTF8", "PYTHONHASHSEED", "GLIBCXX", "FULL_DECODE_ONLY", "PIECEWISE",
    "ALREADY_FIXED", "CROSS_REPO_ALREADY_FIXED", "NO_EXISTING_FIX", "CLEAN_SAFE",
}
GENERIC_ALNUM = {
    "bf16", "fp16", "fp32", "fp64", "fp8", "fp8e4m3", "int8", "int16", "int32", "int64", "uint8", "uint16",
    "uint32", "uint64", "utf8", "utf16", "base64", "sha256", "sha512", "x86", "arm64", "aarch64", "pcie",
    "pytorch2", "cuda12", "cuda11", "ubuntu22", "ubuntu20", "openssl3", "sitepackages", "distpackages",
    "python3", "python2", "float16", "bfloat16", "float32", "float64", "ascend910", "ascend950", "ascend310",
    "ascend200", "w4a8c8", "deepseekv3", "deepseekv4", "qwen25", "qwen35", "glm45",
}
STOP_EN = {
    "about", "above", "after", "again", "against", "because", "before", "being", "below", "between", "both",
    "cannot", "check", "checks", "could", "current", "design", "doing", "during", "each", "error", "errors",
    "every", "expected", "actual", "false", "first", "found", "frame", "frames", "from", "have", "hence", "into",
    "last", "later", "least", "less", "level", "limit", "local", "logic", "match", "maybe", "might", "model",
    "models", "more", "most", "much", "must", "never", "other", "others", "over", "please", "same", "seems",
    "should", "since", "some", "stack", "still", "step", "steps", "that", "their", "them", "then", "there",
    "these", "they", "this", "those", "through", "thus", "traceback", "true", "under", "until", "when", "where",
    "which", "while", "whose", "will", "with", "within", "without", "would", "value", "values", "return",
    "returns", "raise", "raises", "exception", "warning", "warnings", "output", "input", "using", "used",
    "ubuntu", "linux", "python", "torch", "numpy", "ascend", "vllm", "version", "server", "service", "worker",
    "driver", "device", "devices", "files", "failed", "fails", "failure", "happen", "happens", "issue", "issues",
    "start", "started", "startup", "stop", "stops", "argument", "arguments", "function", "functions", "module",
    "modules", "default", "class", "object", "string", "number", "struct", "trace", "traces", "utils", "format",
    "field", "fields", "state", "process", "processes", "thread", "threads", "result", "results", "written",
    "write", "reads", "table", "tables", "usage", "valueerror", "runtimeerror", "logging", "logger", "message",
    "messages", "param", "params", "parameter", "parameters", "setting", "settings", "option", "options",
    "enabled", "disabled", "enable", "disable", "supported", "support", "required", "common", "generic",
    "simple", "single", "multiple", "global", "public", "static", "final", "cases", "case", "example",
    "examples", "refer", "reference", "references", "details", "detail", "shown", "shows", "show", "print",
    "prints", "printed", "call", "calls", "called", "need", "needs", "also", "only", "than", "just", "like",
    "want", "make", "made", "give", "given", "takes", "site", "packages", "package", "workspace", "kernel",
    "kernels", "image", "images", "docker", "container", "containers", "command", "commands", "bash", "shell",
    "export", "printenv", "followed", "follow", "following", "path", "paths", "name", "names", "type", "types",
    "list", "lists", "note", "notes", "warn", "info", "debug", "crit", "emerg", "alert", "notice", "count",
    "counts", "total", "prefix", "suffix", "index", "indices", "size", "sizes", "length", "lengths", "shape",
    "shapes", "range", "ranges", "point", "points", "line", "lines", "file",
    # 领域通用名词：在知识库大多数条目里都会出现，不构成关键短语
    "config", "cache", "memory", "tensor", "tensors", "parallel", "environment", "performance", "runtime",
    "serve", "cross", "token", "tokens", "decode", "quantization", "dtype", "block", "blocks", "expert",
    "experts", "async", "batch", "batches", "prefill", "eager", "platform", "prompt", "prompts", "collect",
    "fixed", "forward", "attention", "summary", "method", "methods", "import", "toolkit", "precision",
    "backend", "graph", "latest", "profiling", "build", "tools", "speculative", "transformers", "buffer",
    "buffers", "engine", "project", "address", "operator", "operators", "information", "remote", "timeout",
    "weight", "weights", "flash", "socket", "store", "additional", "transfer", "compilation", "checkpoint",
    "checkpoints", "invalid", "group", "groups", "request", "requests", "commit", "fault", "streaming",
    "latency", "throughput", "utilization", "capacity", "bandwidth", "threshold", "gradient", "gradients",
    "optimizer", "learning", "schedule", "scheduled", "scheduler", "queue", "queues", "entry", "entries",
    "status", "source", "target", "filter", "filters", "offset", "offsets", "handle", "handles", "signal",
    "signals", "health", "ready", "alive", "dummy", "static", "dynamic", "mode", "flags", "kwargs", "crashed",
    "crashes", "hanging", "blocked", "blocking", "missing", "mismatch", "mismatches", "mismatched",
    "inconsistent", "unexpected", "reproduced", "reproduce", "workaround", "branch", "merged", "commits",
    "release", "releases", "major", "minor", "patch", "hotfix", "audit", "review", "reviews", "affected",
    "verdict", "verdicts", "matrix", "paired", "client", "proxy", "quick", "guide", "links", "pages",
    "official", "checked", "vendor", "product", "products", "commercial", "community", "install", "installed",
    "binary", "binaries", "libraries", "library", "shared", "compile", "compiled", "compiler", "native",
    "feature", "features", "behaviour", "behavior", "broken", "breaks", "tested", "testing", "verified",
    "verify", "validation", "validate", "occurs", "occurred", "happened", "trigger", "triggers", "triggered",
    "caused", "causes", "reasons", "reason", "another", "similar", "different", "difference", "differences",
    "changed", "changes", "change", "updated", "updates", "fixes", "fixed", "fixing", "patches", "regression",
    "regressions", "requirement", "requirements", "optional", "needed", "known", "unknown", "listed", "mapped",
    "mapping", "unset", "reset", "clear", "cleared", "flush", "flushed", "ignore", "ignored", "skip",
    "skipped", "init", "initial", "initialization", "wrapper", "wrappers", "context", "contexts", "manager",
    "managers", "handler", "handlers", "pipeline", "pipelines", "stage", "stages", "phase", "phases",
    "stream", "scheduling", "running", "pointer", "parser", "layer", "layers", "execution", "temperature",
    "caching", "overflow", "plugin", "plugins", "application", "event", "events", "regex", "multi", "order",
    "tiling", "enforce", "stale", "libs", "ojects",
}
STOP_ZH = {
    "的问题", "问题的", "问题时", "情况下", "一种情", "种情况", "这个问", "的时候", "可能导", "能导致", "导致的",
    "会出现", "出现的", "表示", "说明", "需要", "检查", "确认", "排查", "定位", "分析", "处理", "解决", "修复",
    "建议", "注意", "包括", "例如", "比如", "以及", "或者", "还是", "不是", "无法", "失败", "报错", "异常",
    "错误", "日志", "信息", "模型", "推理", "训练", "版本", "环境", "配置", "参数", "设备", "硬件", "软件",
    "用户", "进程", "节点", "任务", "启动", "运行", "服务", "重启", "更新", "升级", "安装", "部署", "系统",
    "框架", "接口", "调用", "文件", "目录", "路径", "数据", "方式", "设置", "默认", "正常", "状态", "过程",
    "场景", "大小", "数量", "级别", "类型", "支持", "发生", "产生", "返回", "输出", "输入", "读取", "写入",
    "加载", "释放", "分配", "回收", "内存", "显存", "算子", "计算", "通信", "集合", "并行", "流水", "性能",
    "精度", "中断", "挂死", "卡死", "超时", "警告", "告警", "故障", "缺陷", "验证", "测试", "回归", "降级",
    "回退", "兼容", "匹配", "范围", "区间", "条件", "否则", "同时", "随后", "之后", "之前", "以上", "以下",
    "其中", "其余", "另外", "其它", "其他", "部分", "全部", "整体", "单个", "多个", "每次", "一次", "多次",
    "第一", "第二", "第三", "最后", "首先", "一般", "通常", "常见", "可以", "如果", "没有", "存在", "出现",
    "导致", "引起", "造成", "进行", "使用", "通过", "相关", "之间", "一个", "这个", "那个", "我们", "你们",
    "他们", "问题", "情况", "现象", "结果", "方法", "原因", "基于", "关于", "对于", "由于", "虽然", "但是",
    "而且", "并且", "因此", "所以", "然后", "接着", "此时", "这时", "这里", "那里", "已经", "尚未", "正在",
    "将会", "应当", "应该", "必须", "不一定",
    # pr-lookup 题面模板句（每题都有）与流程用语
    "是否已", "否已有", "已合入", "合入的", "入的修", "的修复", "无任何", "初始化", "场景下", "对应的", "是否有",
    "有对应", "已知修", "知修复", "给出精", "精确", "判断", "判定", "截至", "时间", "填写", "严格", "禁止",
    "严禁", "编造", "结构", "字段", "要求", "必填", "评测", "题目", "本题", "该题", "案例", "样本", "答案",
    "回答", "复现", "引文", "出处", "依据", "参考", "资料", "来源", "原文", "原文", "链接", "页面", "文档",
    "环境变", "境变量", "变量设", "量设置", "升级到", "的状态", "否存在", "是否存", "配置文", "置文件", "命令行",
    "执行命", "行命令", "对应的", "相应的", "对应的", "相关的", "有关的", "类似的", "同样的", "一样的",
}

# ③ 跨仓关键词：主仓以外的仓在条目全文里怎么认。短名太泛的仓只认 owner/repo 与显式别名。
GENERIC_REPO_SHORT = {"vllm", "pytorch", "runtime", "driver"}
REPO_ALIASES = {
    "vllm-project/vllm": ("vllm-project/vllm", "vllm/vllm", "vllm 上游"),
    "Ascend/pytorch": ("Ascend/pytorch", "pytorch-npu", "torch_npu"),
}


@dataclass
class SymbolSet:
    code_paths: set[str] = field(default_factory=set)
    error_codes: dict[str, str] = field(default_factory=dict)
    functions: set[str] = field(default_factory=set)
    env_vars: set[str] = field(default_factory=set)
    alnum: set[str] = field(default_factory=set)


@dataclass
class Entry:
    path: str
    kind: str
    entry_id: str
    title: str
    category: str | None
    namespace: str | None
    upstream_repos: list[str]
    text_l: str
    fields: dict[str, list[str]]
    symbols: SymbolSet
    tokens: dict[str, tuple[float, str]]


@dataclass
class CaseSpec:
    case_id: str
    pack: str
    stratum: str
    category: str | None
    domain: str | None
    symptom_type: str | None
    primary_repo: str
    cross_repos: list[str]
    symbols: SymbolSet
    tokens: set[str]
    stage: Callable[[Path, str], dict[str, Any]] = field(repr=False)
    maps_to: str | None = None

    @property
    def cross_repo_case(self) -> bool:
        """协议口径的「跨仓题」：按分层标签判，不看修复仓。"""
        return self.stratum in CROSS_REPO_STRATA


@dataclass
class PairResult:
    case_id: str
    pack: str
    stratum: str
    category: str | None
    domain: str | None
    symptom_type: str | None
    cross_repo_case: bool
    cross_repos: list[str]
    entry_path: str
    entry_id: str
    entry_kind: str
    score: float
    s_symbol: float
    s_phrase: float
    s_repo: float
    s_domain: float
    same_category: bool
    features: list[str]

    def row(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "pack": self.pack,
            "stratum": self.stratum,
            "category": self.category or "",
            "domain": self.domain or "",
            "symptom_type": self.symptom_type or "",
            "cross_repo_case": int(self.cross_repo_case),
            "cross_repos": ";".join(self.cross_repos),
            "entry_path": self.entry_path,
            "entry_id": self.entry_id,
            "entry_kind": self.entry_kind,
            "score": f"{self.score:.2f}",
            "score_symbol": f"{self.s_symbol:.2f}",
            "score_phrase": f"{self.s_phrase:.2f}",
            "score_repo": f"{self.s_repo:.2f}",
            "score_domain": f"{self.s_domain:.2f}",
            "same_category": int(self.same_category),
            "features": "; ".join(self.features),
        }

    def brief(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id, "pack": self.pack, "stratum": self.stratum, "entry_path": self.entry_path,
            "entry_id": self.entry_id, "entry_kind": self.entry_kind, "score": self.score,
            "features": self.features,
        }


CSV_COLUMNS = (
    "case_id", "pack", "stratum", "category", "domain", "symptom_type", "cross_repo_case", "cross_repos",
    "entry_path", "entry_id", "entry_kind", "score", "score_symbol", "score_phrase", "score_repo", "score_domain",
    "same_category", "features",
)


# ---------- 文本 → 符号与词元 ----------


def clean_text(text: str) -> str:
    for rx, rep in _RE_CLEAN:
        text = rx.sub(rep, text)
    return text


def _is_camel(tok: str) -> bool:
    return len(tok) >= 8 and any(c.islower() for c in tok[1:]) and any(c.isupper() for c in tok[1:])


def _fn_key(tok: str) -> str:
    return tok.lower().replace("_", "")


def extract_symbols(text: str) -> tuple[SymbolSet, str]:
    """从文本抽特异性符号；返回 (符号集, 去掉符号后的剩余文本，已小写)。"""
    out = SymbolSet()
    cleaned = clean_text(text)

    def _take_path(m: re.Match[str]) -> str:
        base = m.group(1).rsplit("/", 1)[-1].lower()
        if len(base) >= 12 and base not in GENERIC_BASENAMES:
            out.code_paths.add(base)
        return " "

    cleaned = _RE_CODE_PATH.sub(_take_path, cleaned)
    # 错误码先抽：EE1001 / EZ9999 这类码会被后面的驼峰与字母数字规则吞掉。
    for rx, kind in _RE_ERR:
        for m in rx.finditer(cleaned):
            out.error_codes.setdefault(m.group(0).upper(), kind)
        cleaned = rx.sub(" ", cleaned)
    # 函数符号键去掉下划线：gather_v3 与 GatherV3、_process_reqs 与 processreqs 视为同一符号。
    for m in _RE_DOTTED.finditer(cleaned):
        parts = m.group(0).split(".")
        last = parts[-1]
        if not ({p.lower() for p in parts} & GENERIC_DOTTED_PARTS) and len(last) >= 5:
            out.functions.add(_fn_key(m.group(0)))
        if len(last) >= 8 and ("_" in last or _is_camel(last)) and last.lower() not in GENERIC_SNAKE:
            out.functions.add(_fn_key(last))
    cleaned = _RE_DOTTED.sub(" ", cleaned)
    for m in _RE_SNAKE.finditer(cleaned):
        tok = m.group(0)
        if len(tok) >= 8 and tok.lstrip("_") not in GENERIC_SNAKE:
            out.functions.add(_fn_key(tok))
    cleaned = _RE_SNAKE.sub(" ", cleaned)
    for m in _RE_CAMEL.finditer(cleaned):
        tok = m.group(0)
        if _is_camel(tok) and tok not in GENERIC_CAMEL:
            out.functions.add(_fn_key(tok))
    cleaned = _RE_CAMEL.sub(" ", cleaned)
    for m in _RE_ENV.finditer(cleaned):
        if m.group(0) not in GENERIC_ENV:
            out.env_vars.add(m.group(0).upper())
    cleaned = _RE_ENV.sub(" ", cleaned)
    for m in _RE_ALNUM.finditer(cleaned):
        tok = m.group(0)
        if len(tok) >= 6 and tok.lower() not in GENERIC_ALNUM:
            out.alnum.add(tok.lower())
    cleaned = _RE_ALNUM.sub(" ", cleaned)
    return out, cleaned.lower()


def _phrase_tokens(text: str) -> dict[str, float]:
    """英文词（≥ 5 字符，不在停用表）与中文三字短语；值为词元基础权重。"""
    toks: dict[str, float] = {}
    for m in _RE_EN_TOKEN.finditer(text):
        tok = m.group(0)
        if tok in STOP_EN or tok.strip("_") != tok:
            continue
        toks.setdefault(tok, W_PHRASE_EN)
    for run in _RE_ZH_RUN.finditer(text):
        s = run.group(0)
        for i in range(len(s) - 2):
            tri = s[i : i + 3]
            if tri not in STOP_ZH:
                toks.setdefault(tri, W_PHRASE_ZH)
    return toks


def case_tokens(residual_text: str) -> set[str]:
    return set(_phrase_tokens(residual_text))


def _entry_tokens(fields: dict[str, list[str]]) -> dict[str, tuple[float, str]]:
    """条目各字段抽词元，同一词元取系数最高的字段。"""
    out: dict[str, tuple[float, str]] = {}
    for fname, factor in FIELD_FACTOR.items():
        for chunk in fields.get(fname) or []:
            for tok, base in _phrase_tokens(chunk).items():
                prev = out.get(tok)
                if prev is None or factor > FIELD_FACTOR[prev[1]]:
                    out[tok] = (base, fname)
    return out


# ---------- 条目解析（按内容哈希缓存） ----------


def _flatten(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (int, float, bool)):
        return str(obj)
    if isinstance(obj, dict):
        return "\n".join(_flatten(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return "\n".join(_flatten(v) for v in obj)
    return str(obj)


def _unregex(s: str) -> str:
    s = re.sub(r"^\(\?[a-z]+\)", "", s)
    return s.replace("\\.", ".").replace("\\ ", " ").replace("\\-", "-").replace("\\b", " ")


def _build_entry(rel: str, kind: str, entry_id: str, fields: dict[str, list[str]], category: str | None,
                 namespace: str | None, upstream_repos: list[str], title: str) -> Entry:
    full = "\n".join("\n".join(v) for v in fields.values() if v)
    if upstream_repos:
        full += "\n" + "\n".join(upstream_repos)
    symbols, residual = extract_symbols(full)
    return Entry(
        path=rel, kind=kind, entry_id=entry_id, title=title, category=category, namespace=namespace,
        upstream_repos=upstream_repos, text_l=full.lower(), fields=fields, symbols=symbols,
        tokens=_entry_tokens(fields),
    )


def parse_knowledge_cases(rel: str, data: dict[str, Any]) -> list[Entry]:
    namespace = rel.split("/")[1] if rel.count("/") >= 2 else ""
    entries: list[Entry] = []
    for case in data.get("cases") or []:
        if not isinstance(case, dict):
            continue
        cid = str(case.get("id") or rel.rsplit("/", 1)[-1])
        sig = case.get("signature") if isinstance(case.get("signature"), dict) else {}
        diagnosis = []
        for step in case.get("diagnosis") or []:
            diagnosis.append(f"{step.get('check', '')} {step.get('expected', '')}" if isinstance(step, dict) else str(step))
        actions = [str(a.get("do", a) if isinstance(a, dict) else a) for a in case.get("actions") or []]
        upstream = [str(u.get("repo")) for u in case.get("upstream") or [] if isinstance(u, dict) and u.get("repo")]
        fields = {
            "signature": [_unregex(str(sig[k])) for k in ("primary", "fallback") if sig.get(k)],
            "sample_log": [str(x) for x in case.get("sample_log") or []],
            "symptoms": [str(x) for x in case.get("symptoms") or []],
            "title": [str(case.get("title") or "")],
            "body": [
                *[str(case.get(k) or "") for k in ("cause", "root_cause", "fix", "differential")],
                *diagnosis, *actions, " ".join(str(t) for t in case.get("tags") or []),
                _flatten(case.get("quickly_check")), _flatten(case.get("confirm_with")),
            ],
        }
        entries.append(_build_entry(
            f"{rel}#{cid}", "knowledge", cid, fields, str(case.get("category") or "") or None, namespace, upstream,
            str(case.get("title") or ""),
        ))
    return entries


def parse_reference(rel: str, data: dict[str, Any]) -> Entry | None:
    if not (data.get("id") and data.get("type")):
        return None
    fields = {
        "signature": [], "sample_log": [], "symptoms": [],
        "title": [str(data.get("title") or "")],
        "body": [str(data.get("summary") or ""), _flatten(data.get("content")), _flatten(data.get("applies_to"))],
    }
    namespace = rel.split("/")[1] if rel.count("/") >= 2 else ""
    return _build_entry(rel, "reference", str(data["id"]), fields, None, namespace, [], str(data.get("title") or ""))


class EntryCache:
    """按 (相对路径, 内容哈希) 缓存解析结果：沙箱里的文件是源检出的逐字节拷贝，同内容只解析一次。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], list[Entry]] = {}

    def get(self, path: Path, rel: str, kind: str) -> list[Entry]:
        raw = path.read_bytes()
        key = (rel, hashlib.sha256(raw).hexdigest())
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        try:
            data = yaml.load(raw.decode("utf-8", errors="ignore"), Loader=_YamlLoader)
        except yaml.YAMLError:
            data = None
        parsed: list[Entry] = []
        if isinstance(data, dict):
            if kind == "knowledge":
                parsed = parse_knowledge_cases(rel, data)
            else:
                ref = parse_reference(rel, data)
                parsed = [ref] if ref is not None else []
        with self._lock:
            self._cache[key] = parsed
        return parsed


def scan_sandbox(sandbox: Path, cache: EntryCache) -> list[Entry]:
    entries: list[Entry] = []
    for sub in ("knowledge", "references"):
        base = sandbox / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.yaml")):
            if path.name.startswith("_") or not path.is_file():
                continue
            rel = path.relative_to(sandbox).as_posix()
            entries.extend(cache.get(path, rel, sub))
    return entries


# ---------- 打分 ----------


def _repo_keywords(repo: str) -> tuple[str, tuple[str, ...]]:
    """返回 (短名, 关键词)：短名太泛时关键词只有 owner/repo 与别名。"""
    short = repo.rsplit("/", 1)[-1]
    if repo in REPO_ALIASES:
        return short, REPO_ALIASES[repo]
    if short.lower() in GENERIC_REPO_SHORT:
        return short, (repo,)
    return short, (repo, short)


def score_pair(case: CaseSpec, entry: Entry) -> PairResult:
    feats: list[str] = []
    # ① 特异性符号
    s = 0.0
    paths = sorted(case.symbols.code_paths & entry.symbols.code_paths)
    if paths:
        s += min(CAP_CODE_PATH, W_CODE_PATH * len(paths))
        feats.append(f"code_path={','.join(paths[:3])}")
    codes = sorted(set(case.symbols.error_codes) & set(entry.symbols.error_codes))
    if codes:
        s += min(CAP_ERROR_CODE, sum(W_ERROR_CODE.get(case.symbols.error_codes[c], "other") for c in codes))
        feats.append(f"error_code={','.join(codes[:3])}")
    funcs = sorted(case.symbols.functions & entry.symbols.functions)
    if funcs:
        s += min(CAP_FUNCTION, W_FUNCTION * len(funcs))
        feats.append(f"function={','.join(funcs[:3])}")
    envs = sorted(case.symbols.env_vars & entry.symbols.env_vars)
    if envs:
        s += min(CAP_ENV_VAR, W_ENV_VAR * len(envs))
        feats.append(f"env_var={','.join(envs[:3])}")
    alnums = sorted(case.symbols.alnum & entry.symbols.alnum)
    if alnums:
        s += min(CAP_ALNUM, W_ALNUM * len(alnums))
        feats.append(f"alnum={','.join(alnums[:3])}")
    s_symbol = min(CAP_SYMBOL, s)
    # ② 关键短语
    shared = sorted(case.tokens & set(entry.tokens))
    s_phrase = min(CAP_PHRASE, sum(entry.tokens[t][0] * FIELD_FACTOR[entry.tokens[t][1]] for t in shared))
    if shared:
        ranked = sorted(shared, key=lambda t: (-entry.tokens[t][0] * FIELD_FACTOR[entry.tokens[t][1]], t))
        feats.append("phrase=" + ",".join(f"{t}({entry.tokens[t][1]})" for t in ranked[:4]))
    # ③ 跨仓关键词
    s_repo = 0.0
    if case.cross_repos:
        up = sorted(set(entry.upstream_repos) & set(case.cross_repos))
        if up:
            s_repo += W_REPO_UPSTREAM * len(up)
            feats.append(f"repo_upstream={','.join(up)}")
        for repo in case.cross_repos:
            if repo in up:
                continue
            _short, keys = _repo_keywords(repo)
            if repo.lower() in entry.text_l:
                s_repo += W_REPO_FULL
                feats.append(f"repo_text={repo}")
                continue
            for key in keys:
                if key.lower() in entry.text_l:
                    s_repo += W_REPO_SHORT
                    feats.append(f"repo_text={key}")
                    break
        s_repo = min(CAP_REPO, s_repo)
    # ④ 同域
    same_category = case.category is not None and entry.category == case.category
    if same_category:
        s_domain = W_SAME_CATEGORY
        feats.append(f"same_category={case.category}")
    elif entry.namespace and entry.namespace == PACK_NAMESPACE.get(case.pack):
        s_domain = W_SAME_NAMESPACE
        feats.append(f"same_namespace={entry.namespace}")
    else:
        s_domain = 0.0
    return PairResult(
        case_id=case.case_id, pack=case.pack, stratum=case.stratum, category=case.category, domain=case.domain,
        symptom_type=case.symptom_type, cross_repo_case=case.cross_repo_case, cross_repos=list(case.cross_repos),
        entry_path=entry.path, entry_id=entry.entry_id, entry_kind=entry.kind,
        score=round(s_symbol + s_phrase + s_repo + s_domain, 2), s_symbol=round(s_symbol, 2),
        s_phrase=round(s_phrase, 2), s_repo=round(s_repo, 2), s_domain=round(s_domain, 2), same_category=same_category,
        features=feats,
    )


def score_case(case: CaseSpec, entries: list[Entry]) -> list[PairResult]:
    """对一道题的全部条目打分，只返回有信号（疑似分 > 0）的对。"""
    return [p for p in (score_pair(case, e) for e in entries) if p.score > 0]


# ---------- 题集加载 ----------


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _make_case_spec(*, case_id: str, pack: str, stratum: str, category: str | None, domain: str | None,
                    symptom_type: str | None, primary_repo: str, repos: list[str], text: str,
                    stage: Callable[[Path, str], dict[str, Any]], maps_to: str | None = None) -> CaseSpec:
    symbols, residual = extract_symbols(text)
    return CaseSpec(
        case_id=case_id, pack=pack, stratum=stratum, category=category, domain=domain, symptom_type=symptom_type,
        primary_repo=primary_repo, cross_repos=sorted({r for r in repos if r != primary_repo}), symbols=symbols,
        tokens=case_tokens(residual), stage=stage, maps_to=maps_to,
    )


def load_inference_cases(pack_dir: Path, source_root: Path) -> tuple[list[CaseSpec], list[dict[str, Any]]]:
    """inference-v1：题面 + oracle（resolution、修复改动文件）做离线审计文本；沙箱参数与 run_inference_eval.prepare_case_sandbox 一致。"""
    manifest = _read_json(pack_dir / "manifest.json")
    manifest_cases = list(manifest.get("cases") or [])
    out: list[CaseSpec] = []
    for entry in manifest_cases:
        sample = yaml.load((pack_dir / str(entry["sample_file"])).read_text(encoding="utf-8"), Loader=_YamlLoader)
        inp = sample.get("input") or {}
        prop = sample.get("proposed") or {}
        exp = sample.get("expected") or {}
        text = "\n".join([
            str(inp.get("title") or ""), str(inp.get("body") or ""), str(exp.get("resolution") or ""),
            *[str(p) for p in prop.get("changed_files") or []],
        ])

        repos = [str(r) for r in entry.get("required_repos") or [entry.get("repo")]]
        out.append(_make_case_spec(
            case_id=str(entry["id"]), pack=INFERERENCE_PACK, stratum=str(entry.get("tier") or "standard"),
            category=str(entry.get("category") or "") or None, domain=None, symptom_type=None,
            primary_repo=str(entry.get("repo") or ""), repos=repos, text=text,
            stage=inference_stage(source_root, entry, manifest_cases),
        ))
    return out, manifest_cases


def inference_stage(source_root: Path, entry: dict[str, Any], manifest_cases: list[dict[str, Any]]) -> Callable[[Path, str], dict[str, Any]]:
    """与 run_inference_eval.prepare_case_sandbox 同参数的沙箱 staging：本题 issue 与修复 PR 号都进剥离清单。"""

    def stage(dest: Path, kb_mode: str) -> dict[str, Any]:
        strip_issues, strip_prs, strip_paths = asof.overlap_strip_set(manifest_cases, str(entry["id"]))
        strip_origin_keys = asof.overlap_origin_keys(manifest_cases or [], str(entry["id"]))
        return asof.stage_sleuth_asof(
            source_root, dest, str(entry["asof_cutoff_utc"]),
            exclude_issue=int(entry["issue_number"]) if entry.get("issue_number") is not None else None,
            exclude_prs=tuple(sorted(asof._pr_numbers(entry))), kb_mode=kb_mode,
            strip_issues=strip_issues, strip_prs=strip_prs, strip_paths=strip_paths,
            strip_origin_keys=strip_origin_keys,
        )

    return stage


def _repo_of_ref(ref: str) -> str:
    return str(ref).rsplit("#", 1)[0]


def load_pr_lookup_cases(pack_dir: Path, source_root: Path) -> list[CaseSpec]:
    """pr-lookup-v1：复用运行器的 adapt_manifest_cases / load_cases / stage_sleuth_sandbox；同域用 symptom_type 映射。"""
    mod = _pack.load(pack_dir / "scripts" / "run_pr_lookup_eval.py")
    adapted = mod.adapt_manifest_cases(list(_read_json(pack_dir / "manifest.json").get("cases") or []))
    out: list[CaseSpec] = []
    for loaded in mod.load_cases(pack_dir, split="all"):
        entry = loaded["manifest_entry"]
        cid = str(loaded["case_id"])
        oracle = _read_json(pack_dir / "oracles" / f"{cid}.oracle.json")
        fixes = [f for f in oracle.get("expected_fixes") or [] if isinstance(f, dict)]
        text = "\n".join([
            loaded["prompt_text"], str(oracle.get("summary") or ""), *[str(f.get("subject") or "") for f in fixes],
        ])
        repos = sorted({
            *[str(f.get("repo")) for f in fixes if f.get("repo")],
            *[_repo_of_ref(str(r)) for r in entry.get("expected_pr_refs") or []],
        })
        symptom = str(entry.get("symptom_type") or "") or None

        def stage(dest: Path, kb_mode: str, _c=loaded, _a=adapted) -> dict[str, Any]:
            return mod.stage_sleuth_sandbox(_c, dest=dest, source_root=source_root, kb_mode=kb_mode, adapted_manifest_cases=_a)

        out.append(_make_case_spec(
            case_id=cid, pack=PR_LOOKUP_PACK, stratum=str(entry.get("track") or ""),
            category=SYMPTOM_TO_CATEGORY.get(symptom or ""), domain=str(entry.get("domain") or "") or None,
            symptom_type=symptom, primary_repo=PR_LOOKUP_PRIMARY_REPO, repos=repos, text=text, stage=stage,
        ))
    return out


def field_scene_strip_cases(manifest_cases: list[dict[str, Any]], inference_manifest_cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """field-scene-v1 的剥离清单：本包 source_kernel 与 inference-v1 清单取并集（同 run_field_scene._strip_manifest_cases）。"""
    out: list[dict[str, Any]] = []
    for c in manifest_cases:
        sk = c.get("source_kernel") or {}
        if not sk.get("issue_number") and not sk.get("origin_key"):
            continue
        out.append({
            "id": str(c.get("id")), "issue_number": int(sk["issue_number"]) if sk.get("issue_number") else None,
            "origin_key": sk.get("origin_key"),
            "fixing_pr_refs": list(sk.get("fixing_pr_refs") or []), "upstream_kb_overlap": list(c.get("upstream_kb_overlap") or []),
        })
    for c in inference_manifest_cases:
        if not c.get("issue_number") and not c.get("origin_key"):
            continue
        out.append({
            "id": str(c.get("id")), "issue_number": int(c["issue_number"]) if c.get("issue_number") else None,
            "origin_key": c.get("origin_key"),
            "fixing_pr_refs": list(c.get("fixing_pr_refs") or []), "upstream_kb_overlap": list(c.get("upstream_kb_overlap") or []),
        })
    return out


def load_field_scene_cases(pack_dir: Path, source_root: Path, inference_manifest_cases: list[dict[str, Any]]) -> list[CaseSpec]:
    manifest = _read_json(pack_dir / "manifest.json")
    strip_cases = field_scene_strip_cases(list(manifest.get("cases") or []), inference_manifest_cases)
    out: list[CaseSpec] = []
    for entry in manifest.get("cases") or []:
        sk = entry.get("source_kernel") or {}
        sample = yaml.load((pack_dir / str(entry["sample_file"])).read_text(encoding="utf-8"), Loader=_YamlLoader)
        exp = sample.get("expected") or {}
        text = "\n".join([
            str((sample.get("input") or {}).get("phenomenon") or ""), str(exp.get("reference_summary") or ""),
            _flatten(exp.get("root_cause_terms")),
            *[str(a.get("quote") or "") for a in sample.get("artifacts") or [] if isinstance(a, dict)],
            *[str(p) for p in sk.get("changed_files") or []],
        ])

        repos = [str(r) for r in (sample.get("proposed") or {}).get("required_repos") or [sk.get("repo")]]
        out.append(_make_case_spec(
            case_id=str(entry["id"]), pack=FIELD_SCENE_PACK, stratum=str(entry.get("slice") or ""),
            category=str(sk.get("category") or "") or None, domain=None, symptom_type=None,
            primary_repo=str(sk.get("repo") or ""), repos=repos, text=text,
            stage=field_scene_stage(source_root, entry, sk, strip_cases),
            maps_to=str(sk.get("sample_id") or "") if sk.get("pack") == f"eval/bench/{INFERERENCE_PACK}" else None,
        ))
    return out


def field_scene_stage(source_root: Path, entry: dict[str, Any], sk: dict[str, Any], strip_cases: list[dict[str, Any]]) -> Callable[[Path, str], dict[str, Any]]:
    """与 run_field_scene 的 staging 同参数：剥离清单取两包并集，本题（source_kernel）修复 PR 号进 references/ 的剥离清单。"""

    def stage(dest: Path, kb_mode: str) -> dict[str, Any]:
        strip_issues, strip_prs, strip_paths = asof.overlap_strip_set(strip_cases, str(entry["id"]))
        strip_origin_keys = asof.overlap_origin_keys(strip_cases or [], str(entry["id"]))
        cutoff = str(sk.get("asof_cutoff_utc") or "")
        return asof.stage_sleuth_asof(
            source_root, dest, cutoff, exclude_issue=int(sk["issue_number"]) if sk.get("issue_number") else None,
            exclude_prs=tuple(sorted(asof._pr_numbers(sk))), kb_mode=kb_mode,
            strip_issues=strip_issues, strip_prs=strip_prs, strip_paths=strip_paths,
            strip_origin_keys=strip_origin_keys,
        )

    return stage


# ---------- 扫描 ----------


def stage_and_scan(case: CaseSpec, source_root: Path, kb_mode: str, cache: EntryCache, work_root: Path) -> tuple[list[PairResult], dict[str, Any]]:
    """按 asof.py 剥离逻辑生成沙箱、扫条目、打分；沙箱用完即删。"""
    dest = work_root / case.case_id
    stats = case.stage(dest, kb_mode)
    try:
        entries = scan_sandbox(dest, cache)
    finally:
        shutil.rmtree(dest, ignore_errors=True)
    pairs = score_case(case, entries)
    info = {
        "truncation_method": stats.get("truncation_method"),
        "removed_case_ids": stats.get("removed_case_ids", 0),
        "entries_in_sandbox": len(entries),
        "pairs_with_signal": len(pairs),
    }
    return pairs, info


def run_audit(cases: list[CaseSpec], source_root: Path, kb_mode: str, workers: int) -> tuple[list[PairResult], dict[str, dict[str, Any]]]:
    cache = EntryCache()
    infos: dict[str, dict[str, Any]] = {}
    all_pairs: list[PairResult] = []
    lock = threading.Lock()

    def _one(case: CaseSpec) -> tuple[str, list[PairResult], dict[str, Any]]:
        with tempfile.TemporaryDirectory(prefix="leak-audit-") as td:
            pairs, info = stage_and_scan(case, source_root, kb_mode, cache, Path(td))
            return case.case_id, pairs, info

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for cid, pairs, info in pool.map(_one, cases):
            with lock:
                infos[cid] = info
                all_pairs.extend(pairs)
    all_pairs.sort(key=lambda p: (p.case_id, -p.score, p.entry_path))
    return all_pairs, infos


# ---------- 汇总与输出 ----------


def _pair_sort_key(p: PairResult) -> tuple:
    return (-p.score, p.case_id, p.entry_path)


def top1_by_case(pairs: list[PairResult], case_ids: list[str]) -> dict[str, PairResult | None]:
    """每题疑似分最高的对；同分取条目路径字典序最小者。"""
    best: dict[str, PairResult] = {}
    for p in pairs:
        cur = best.get(p.case_id)
        if cur is None or p.score > cur.score or (p.score == cur.score and p.entry_path < cur.entry_path):
            best[p.case_id] = p
    return {cid: best.get(cid) for cid in case_ids}


def _histogram(pairs: list[PairResult]) -> dict[str, int]:
    bins = ("0", "(0,2)", "[2,4)", "[4,6)", "[6,8)", "[8,12)", ">=12")
    counts = {b: 0 for b in bins}
    for p in pairs:
        s = p.score
        key = "(0,2)" if s < 2 else "[2,4)" if s < 4 else "[4,6)" if s < 6 else "[6,8)" if s < 8 else "[8,12)" if s < 12 else ">=12"
        counts[key] += 1
    return counts


def build_summary(*, cases: list[CaseSpec], pairs: list[PairResult], infos: dict[str, dict[str, Any]],
                  identity: dict[str, Any], kb_mode: str, field_items: list[dict[str, Any]] | None,
                  generated_at: str, workers: int) -> dict[str, Any]:
    case_ids = [c.case_id for c in cases]
    top1 = top1_by_case(pairs, case_ids)
    flagged = {cid: p for cid, p in top1.items() if p is not None and p.score >= SUSPECT_THRESHOLD}
    by_pack: dict[str, dict[str, Any]] = {}
    for pack in sorted({c.pack for c in cases}):
        ids = [c.case_id for c in cases if c.pack == pack]
        k = sum(1 for cid in ids if cid in flagged)
        by_pack[pack] = {"cases": len(ids), "top1_ge_threshold": k, "rate": round(k / len(ids), 4) if ids else None}
    by_stratum: dict[str, dict[str, Any]] = {}
    for c in cases:
        d = by_stratum.setdefault(f"{c.pack}/{c.stratum}", {"cases": 0, "top1_ge_threshold": 0})
        d["cases"] += 1
        d["top1_ge_threshold"] += 1 if c.case_id in flagged else 0
    for d in by_stratum.values():
        d["rate"] = round(d["top1_ge_threshold"] / d["cases"], 4) if d["cases"] else None
    feature_hits: Counter[str] = Counter()
    for p in pairs:
        for f in p.features:
            feature_hits[f.split("=", 1)[0]] += 1
    ranked = sorted(pairs, key=_pair_sort_key)
    global_top = ranked[:GLOBAL_TOP_N]
    global_keys = {(p.case_id, p.entry_path) for p in global_top}
    queue: list[dict[str, Any]] = []
    for p in ranked:
        reasons = []
        if flagged.get(p.case_id) is p:
            reasons.append("top1>=threshold")
        if (p.case_id, p.entry_path) in global_keys:
            reasons.append(f"global_top{GLOBAL_TOP_N}")
        if reasons:
            queue.append({**p.brief(), "reason": reasons})
    # 分层抽样（固定种子）：跨仓题的中低分段对 + 中低分段同 category 对。
    mid_low = [p for p in ranked if 0 < p.score < SUSPECT_THRESHOLD]
    cross_ids = {c.case_id for c in cases if c.cross_repo_case}
    pool_cross = sorted((p for p in mid_low if p.case_id in cross_ids), key=lambda p: (p.case_id, -p.score, p.entry_path))
    pool_same = sorted((p for p in mid_low if p.same_category), key=lambda p: (p.case_id, -p.score, p.entry_path))
    samp_cross = sorted(random.Random(SAMPLE_SEED).sample(pool_cross, min(SAMPLE_SIZE, len(pool_cross))), key=_pair_sort_key) if pool_cross else []
    samp_same = sorted(random.Random(SAMPLE_SEED).sample(pool_same, min(SAMPLE_SIZE, len(pool_same))), key=_pair_sort_key) if pool_same else []
    return {
        "schema_version": AUDIT_VERSION,
        "generated_at": generated_at,
        "sleuth_commit": identity.get("sleuth_commit"),
        "kb_digest": identity.get("kb_digest"),
        "kb_mode": kb_mode,
        "workers": workers,
        "sandbox_parity": SANDBOX_PARITY,
        "protocol": {
            "suspect_threshold": SUSPECT_THRESHOLD,
            "global_top_n": GLOBAL_TOP_N,
            "sample_seed": SAMPLE_SEED,
            "sample_size": SAMPLE_SIZE,
            "cross_repo_strata": sorted(CROSS_REPO_STRATA),
            "weights": {
                "symbol": {
                    "code_path": W_CODE_PATH, "code_path_cap": CAP_CODE_PATH,
                    "error_code": dict(W_ERROR_CODE), "error_code_cap": CAP_ERROR_CODE,
                    "function": W_FUNCTION, "function_cap": CAP_FUNCTION,
                    "env_var": W_ENV_VAR, "env_var_cap": CAP_ENV_VAR,
                    "alnum": W_ALNUM, "alnum_cap": CAP_ALNUM, "cap": CAP_SYMBOL,
                },
                "phrase": {"en": W_PHRASE_EN, "zh": W_PHRASE_ZH, "field_factor": dict(FIELD_FACTOR), "cap": CAP_PHRASE},
                "repo": {"upstream_field": W_REPO_UPSTREAM, "full_ref": W_REPO_FULL, "short_name": W_REPO_SHORT, "cap": CAP_REPO},
                "domain": {"same_category": W_SAME_CATEGORY, "same_namespace": W_SAME_NAMESPACE},
                "symptom_to_category": dict(SYMPTOM_TO_CATEGORY),
            },
        },
        "scan": {
            "cases": len(cases),
            "by_pack": {pack: sum(1 for c in cases if c.pack == pack) for pack in sorted({c.pack for c in cases})},
            "cross_repo_cases": len(cross_ids),
            "entries_in_sandbox_min": min((i["entries_in_sandbox"] for i in infos.values()), default=None),
            "entries_in_sandbox_max": max((i["entries_in_sandbox"] for i in infos.values()), default=None),
            "pairs_total": sum(i["entries_in_sandbox"] for i in infos.values()),
            "pairs_with_signal": len(pairs),
            "pairs_ge_threshold": sum(1 for p in pairs if p.score >= SUSPECT_THRESHOLD),
            "sandboxes_empty": sum(1 for i in infos.values() if i["entries_in_sandbox"] == 0),
        },
        "stats": {
            "cases_with_top1_ge_threshold": len(flagged),
            "top1_ge_threshold_rate": round(len(flagged) / len(cases), 4) if cases else None,
            "by_pack": by_pack,
            "by_stratum": by_stratum,
            "score_histogram": _histogram(pairs),
            "feature_hit_pairs": dict(sorted(feature_hits.items())),
        },
        "high_review": {
            "per_case_top1": [p.brief() for p in flagged.values()],
            "global_top": [p.brief() for p in global_top],
            "queue_size": len(queue),
            "queue": queue,
        },
        "sampling": {
            "seed": SAMPLE_SEED,
            "size": SAMPLE_SIZE,
            "mid_low_definition": f"0 < score < {SUSPECT_THRESHOLD}",
            "cross_repo_pool": len(pool_cross),
            "cross_repo_sample": [p.brief() for p in samp_cross],
            "mid_low_same_category_pool": len(pool_same),
            "mid_low_same_category_sample": [p.brief() for p in samp_same],
        },
        "field_scene_mapping": {
            "pack": FIELD_SCENE_PACK,
            "cases": len(field_items or []),
            "kernel_top1_ge_threshold": sum(1 for it in field_items or [] if it.get("kernel_score", 0) >= SUSPECT_THRESHOLD),
            "items": field_items or [],
        },
        "triage": {
            "confirmed_leak": None, "same_domain_other_cause": None, "unrelated": None,
            "note": "人工三分类结果写入本目录 review.md；README 只回填脱敏统计（确认泄漏数 / 疑似率 / 抽样漏检数）。",
        },
    }


def _fmt_score(v: float) -> str:
    return f"{v:.2f}"


def _render_review(summary: dict[str, Any]) -> str:
    hr = summary["high_review"]
    smp = summary["sampling"]
    lines = [
        "# 语义泄漏抽查：人工三分类记录",
        "",
        f"- 生成时间：{summary['generated_at']}；沙箱模式：`{summary['kb_mode']}`；疑似阈值：{summary['protocol']['suspect_threshold']}",
        "- 本文件由 `scripts/eval_bench/leak_audit.py` 生成骨架，不入仓；分类结果由人工初判填写。",
        "",
        "三分类口径：确认泄漏 / 同域不同根因 / 无关（定义见 `eval/bench/PROTOCOL.md`「语义泄漏抽查」）。",
        "",
        "## 一、高分段全审（每题 Top-1 且 ≥ 阈值，外加全局 Top-30）",
        "",
        "| 题号 | 包 | 条目路径 | 疑似分 | 命中特征 | 入队原因 | 分类 | 备注 |",
        "|---|---|---|---:|---|---|---|---|",
    ]
    for it in hr["queue"]:
        feats = "; ".join(it["features"]).replace("|", "\\|")
        lines.append(
            f"| {it['case_id']} | {it['pack']} | `{it['entry_path']}` | {_fmt_score(it['score'])} | {feats} | "
            f"{', '.join(it['reason'])} |  |  |"
        )
    lines += [
        "",
        "## 二、漏检校验随机抽样（固定种子 20261231，各 20 对）",
        "",
        "### 2.1 跨仓题（`hard_cross_repo` + `T4b`）中低分段",
        "",
        "| 题号 | 包 | 条目路径 | 疑似分 | 命中特征 | 分类 | 备注 |",
        "|---|---|---|---:|---|---|---|",
    ]
    for it in smp["cross_repo_sample"]:
        feats = "; ".join(it["features"]).replace("|", "\\|")
        lines.append(f"| {it['case_id']} | {it['pack']} | `{it['entry_path']}` | {_fmt_score(it['score'])} | {feats} |  |  |")
    lines += [
        "",
        "### 2.2 中低分段同 category 候选对",
        "",
        "| 题号 | 包 | 条目路径 | 疑似分 | 命中特征 | 分类 | 备注 |",
        "|---|---|---|---:|---|---|---|",
    ]
    for it in smp["mid_low_same_category_sample"]:
        feats = "; ".join(it["features"]).replace("|", "\\|")
        lines.append(f"| {it['case_id']} | {it['pack']} | `{it['entry_path']}` | {_fmt_score(it['score'])} | {feats} |  |  |")
    lines += [
        "",
        "## 三、汇总（人工填写）",
        "",
        "- 确认泄漏：__ 对（涉及 __ 题）",
        "- 同域不同根因：__ 对",
        "- 无关：__ 对",
        "- 抽样漏检：__ / 40",
        "- 回填 README 脱敏统计：确认泄漏数 / 疑似率 / 抽样漏检数",
        "",
    ]
    return "\n".join(lines)


def write_outputs(out_dir: Path, pairs: list[PairResult], summary: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "audit.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for p in pairs:
            w.writerow(p.row())
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "review.md").write_text(_render_review(summary), encoding="utf-8")


def field_scene_mapping(field_dir: Path, source_root: Path, kb_mode: str, workers: int,
                        inference_manifest: list[dict[str, Any]], main_cases: list[CaseSpec],
                        main_pairs: list[PairResult]) -> list[dict[str, Any]]:
    """14 题 field-scene 的映射命中：内核题在 150 题扫描里的 Top-1，与按两包并集剥离后的沙箱里各扫一次的 Top-1。"""
    field_cases = load_field_scene_cases(field_dir, source_root, inference_manifest)
    field_pairs, _ = run_audit(field_cases, source_root, kb_mode, workers)
    kernel_top = top1_by_case(main_pairs, [c.case_id for c in main_cases])
    field_top = top1_by_case(field_pairs, [c.case_id for c in field_cases])
    items: list[dict[str, Any]] = []
    for c in field_cases:
        kt = kernel_top.get(c.maps_to or "")
        ft = field_top.get(c.case_id)
        items.append({
            "field_case_id": c.case_id, "kernel_case_id": c.maps_to,
            "kernel_top1_entry": kt.entry_path if kt else None, "kernel_score": kt.score if kt else 0.0,
            "field_top1_entry": ft.entry_path if ft else None, "field_score": ft.score if ft else 0.0,
            "same_top1": bool(kt and ft and kt.entry_path == ft.entry_path),
        })
    return items


# ---------- CLI ----------


def _pin_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None or (getattr(stream, "encoding", "") or "").replace("-", "").lower() == "utf8":
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="语义泄漏抽查：扫实际剥离沙箱里的 knowledge/ 与 references/ 条目，按疑似分排队供人工三分类。"
    )
    parser.add_argument("--sleuth-root", type=Path, default=None, help="剥离前源检出根；默认脚本所在仓库根。")
    parser.add_argument("--pack", choices=("all", INFERERENCE_PACK, PR_LOOKUP_PACK), default="all")
    parser.add_argument("--ids", default="", help="逗号分隔的题号，只跑这些题。")
    parser.add_argument("--limit", type=int, default=None, help="每包只取前 N 题（调试用）。")
    parser.add_argument("--kb-mode", choices=("current-stripped", "asof-git"), default="current-stripped")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out-dir", type=Path, default=None, help="输出目录；默认 eval-reports/bench/leak-audit/<日期>/。")
    parser.add_argument("--skip-field-scene", action="store_true", help="不跑 field-scene-v1 的 14 题映射。")
    parser.add_argument("--overwrite", action="store_true", help="输出目录已有 summary.json 时覆盖。")
    return parser


def main(argv: list[str] | None = None) -> int:
    _pin_utf8_stdio()
    args = _build_parser().parse_args(argv)
    repo_root = Path(__file__).resolve().parents[2]
    source_root = Path(args.sleuth_root).resolve() if args.sleuth_root else repo_root
    inference_dir = repo_root / "eval" / "bench" / INFERERENCE_PACK
    pr_dir = repo_root / "eval" / "bench" / PR_LOOKUP_PACK
    field_dir = repo_root / "eval" / "bench" / FIELD_SCENE_PACK
    wanted = {s.strip() for s in args.ids.split(",") if s.strip()} or None

    cases: list[CaseSpec] = []
    inference_manifest: list[dict[str, Any]] = []
    if args.pack in ("all", INFERERENCE_PACK):
        inf_cases, inference_manifest = load_inference_cases(inference_dir, source_root)
        cases.extend(inf_cases)
    if args.pack in ("all", PR_LOOKUP_PACK):
        cases.extend(load_pr_lookup_cases(pr_dir, source_root))
    if wanted:
        cases = [c for c in cases if c.case_id in wanted]
    if args.limit is not None:
        by_pack: dict[str, int] = {}
        limited: list[CaseSpec] = []
        for c in cases:
            if by_pack.get(c.pack, 0) >= args.limit:
                continue
            by_pack[c.pack] = by_pack.get(c.pack, 0) + 1
            limited.append(c)
        cases = limited
    if not cases:
        print("No cases matched filters.", file=sys.stderr)
        return 2

    date = runner.now_iso()[:10]
    out_dir = (args.out_dir or (repo_root / "eval-reports" / "bench" / "leak-audit" / date)).resolve()
    if (out_dir / "summary.json").exists() and not args.overwrite:
        print(f"Refusing to overwrite existing {out_dir / 'summary.json'} (use --overwrite).", file=sys.stderr)
        return 2

    pairs, infos = run_audit(cases, source_root, args.kb_mode, args.workers)

    field_items: list[dict[str, Any]] | None = None
    if not args.skip_field_scene and args.pack == "all" and not wanted and args.limit is None and field_dir.is_dir():
        field_items = field_scene_mapping(field_dir, source_root, args.kb_mode, args.workers, inference_manifest, cases, pairs)

    identity = runner.source_checkout_identity(source_root)
    summary = build_summary(
        cases=cases, pairs=pairs, infos=infos, identity=identity, kb_mode=args.kb_mode, field_items=field_items,
        generated_at=runner.now_iso(), workers=args.workers,
    )
    write_outputs(out_dir, pairs, summary)
    print(json.dumps({
        "out_dir": str(out_dir),
        "cases": summary["scan"]["cases"],
        "pairs_with_signal": summary["scan"]["pairs_with_signal"],
        "cases_with_top1_ge_threshold": summary["stats"]["cases_with_top1_ge_threshold"],
        "queue_size": summary["high_review"]["queue_size"],
        "field_scene_kernel_top1_ge_threshold": summary["field_scene_mapping"]["kernel_top1_ge_threshold"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
