#!/usr/bin/env bash
# 把 bench 的 cmd 后端接到 scripts/agent_adapter.py（stage runner 的 SLEUTH_* 协议）上。
#
# 用法（以 pr-lookup-v1 为例，agent 换成 adapter 支持的 echo / claude / dsh / command）：
#   python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py --split mini-dev --backend cmd \
#     --cmd "bash eval/bench/examples/adapter_bridge.sh claude"
#
# 做三件事：读 stdin 题面写成临时 tasks.json；把 EVAL_* 换算成 SLEUTH_*；
# 调 agent_adapter.py，并把报告原样打印到 stdout 交给 bench 运行器。
set -euo pipefail

AGENT="${1:?usage: adapter_bridge.sh <echo|claude|dsh|command>}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

printf '%s' "$(cat)" > "$WORK/prompt.md"
CASE_ID="${EVAL_CASE_ID:-bridge-case}"
cat > "$WORK/tasks.json" <<JSON
{"samples": [{"id": "${CASE_ID}", "source": "eval-bench", "input": {"prompt_file": "${WORK}/prompt.md"}}]}
JSON

export SLEUTH_OUTPUT="$WORK"
export SLEUTH_SAMPLE_ID="$CASE_ID"
export SLEUTH_TRACE="${EVAL_TRACE:-$WORK/trace.yaml}"
export SLEUTH_OUT="$WORK/report.md"
export SLEUTH_ROOT="${EVAL_SLEUTH_DIR:-$REPO_ROOT}"
export SLEUTH_AGENT_CMD="${SLEUTH_AGENT_CMD:-[]}"

cd "$REPO_ROOT"
python3 scripts/agent_adapter.py --agent "$AGENT" --timeout "${EVAL_TIMEOUT_S:-600}" >&2
cat "$WORK/report.md"
