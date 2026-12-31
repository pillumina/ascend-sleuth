#!/usr/bin/env bash
# 把 bench 的 cmd 后端接到 scripts/agent_adapter.py（stage runner 的 SLEUTH_* 协议）上。
# 桥本身不改 agent_adapter.py：建单命令写进 $WORK/prompt.md，经 tasks.json 的 input 进入提示词。
#
# 用法（以 pr-lookup-v1 为例，agent 换成 adapter 支持的 echo / claude / dsh / command）：
#   python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py --split mini-dev --backend cmd \
#     --cmd "bash $PWD/eval/bench/examples/adapter_bridge.sh command" --model-id <模型标识>
#
# 环境变量（由 bench 运行器透出）：
#   EVAL_SLEUTH_DIR  逐题剥离沙箱根（必需；缺失就退 125，不回退到桥所在检出）
#   EVAL_MODEL_ID    --model-id 的值（必需；缺失就退 125）
#   EVAL_TRACE       过程记录路径；建单命令写在 $(dirname "$EVAL_TRACE") 下，不传 --traces-dir 时会写进主检出
# 回传：逐题的 harness_session 与 model_id 写到 $(dirname "$EVAL_TRACE")/run_meta_partial.json，
# 失败写 {"bridge_failed": true, "reason": ...} 并退 125（避开 124 超时），stdout 保持为空。
set -euo pipefail

AGENT="${1:?usage: adapter_bridge.sh <echo|claude|dsh|command>}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# 轨迹目录先定下来：失败路径也要能写 run_meta_partial.json。
if [[ -n "${EVAL_TRACE:-}" ]]; then
  TRACE_ABS="$(python3 -c 'import os,sys; print(os.path.abspath(sys.argv[1]))' "$EVAL_TRACE")"
else
  TRACE_ABS="$WORK/trace.yaml"
fi
TRACES_DIR="$(dirname "$TRACE_ABS")"
PARTIAL_FILE="$TRACES_DIR/run_meta_partial.json"

write_bridge_failure() {
  local reason="$1"
  mkdir -p "$TRACES_DIR" 2>/dev/null || true
  python3 - "$PARTIAL_FILE" "$reason" <<'PY' >/dev/null 2>&1 || true
import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(
    json.dumps({"bridge_failed": True, "reason": sys.argv[2]}, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
PY
  exit 125
}

if [[ -z "${EVAL_SLEUTH_DIR:-}" ]]; then
  write_bridge_failure "missing EVAL_SLEUTH_DIR"
fi
if [[ -z "${EVAL_MODEL_ID:-}" ]]; then
  write_bridge_failure "missing EVAL_MODEL_ID"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAIN_CHECKOUT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "$MAIN_CHECKOUT" ]]; then
  write_bridge_failure "cannot resolve main checkout from $SCRIPT_DIR"
fi
if [[ ! -f "$MAIN_CHECKOUT/scripts/trace_begin.py" ]]; then
  write_bridge_failure "missing trace_begin.py under $MAIN_CHECKOUT"
fi

abs_path() {
  python3 -c 'import os,sys; print(os.path.abspath(sys.argv[1]))' "$1"
}
SLEUTH_DIR_ABS="$(abs_path "$EVAL_SLEUTH_DIR")"
CASE_ID="${EVAL_CASE_ID:-bridge-case}"
SANITIZED_CASE="$(printf '%s' "$CASE_ID" | tr -c 'A-Za-z0-9._-' '-')"
SLUG="$(date +%Y-%m-%d)-eval-${SANITIZED_CASE}"
BUILD_CMD="python3 \"${MAIN_CHECKOUT}/scripts/trace_begin.py\" --slug \"${SLUG}\" --repo \"${SLEUTH_DIR_ABS}\" --no-sync --traces-dir \"${TRACES_DIR}\" --model \"${EVAL_MODEL_ID}\""

printf '%s' "$(cat)" > "$WORK/problem.md"
{
  printf '%s\n\n' "$(cat "$WORK/problem.md")"
  printf '本环境没有 scripts/，只用下面这一条命令建单，不要手写 trace header：\n'
  printf '%s\n' "$BUILD_CMD"
} > "$WORK/prompt.md"

python3 - "$WORK/prompt.md" "$WORK/tasks.json" "$CASE_ID" <<'PY'
import json, sys
from pathlib import Path
prompt_path, tasks_path, case_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
text = prompt_path.read_text(encoding="utf-8")
doc = {
    "samples": [
        {
            "id": case_id,
            "source": "eval-bench",
            "input": {"prompt_file": str(prompt_path), "prompt": text},
        }
    ]
}
tasks_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
PY

export SLEUTH_OUTPUT="$WORK"
export SLEUTH_SAMPLE_ID="$CASE_ID"
export SLEUTH_TRACE="$TRACE_ABS"
export SLEUTH_OUT="$WORK/report.md"
export SLEUTH_ROOT="$SLEUTH_DIR_ABS"
export SLEUTH_AGENT_CMD="${SLEUTH_AGENT_CMD:-[]}"

SESSIONS_ROOT="${DSH_HOME:-$HOME/.dsh}/sessions"
snapshot_sessions() {
  if [[ -d "$SESSIONS_ROOT" ]]; then
    find "$SESSIONS_ROOT" -mindepth 1 -type d -print 2>/dev/null || true
  fi
}
BEFORE_SESSIONS="$(snapshot_sessions)"

cd "$MAIN_CHECKOUT"
set +e
python3 scripts/agent_adapter.py --agent "$AGENT" --timeout "${EVAL_TIMEOUT_S:-600}" >&2
ADAPTER_RC=$?
set -e
if [[ $ADAPTER_RC -ne 0 ]]; then
  exit "$ADAPTER_RC"
fi

SESSION_ID="$(
  BEFORE="$BEFORE_SESSIONS" AFTER="$(snapshot_sessions)" python3 - <<'PY'
import os, re
before = {p for p in os.environ.get("BEFORE", "").splitlines() if p}
after = [p for p in os.environ.get("AFTER", "").splitlines() if p and p not in before]
names = sorted({os.path.basename(p) for p in after})
sid_re = re.compile(r"^(?:session-)?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
cands = sorted({n for n in names if n.startswith("session-") or sid_re.match(n)})
if len(cands) != 1:
    raise SystemExit(0)
name = cands[0]
if sid_re.match(name) and not name.startswith("session-"):
    name = "session-" + name
print(name)
PY
)"
if [[ -z "$SESSION_ID" ]]; then
  write_bridge_failure "missing DSH session id: no unique new session directory under $SESSIONS_ROOT"
fi

# trace_begin 按 slug 写 <traces-dir>/<slug>.yaml；把这份真实轨迹落到 EVAL_TRACE，覆盖 adapter 的兜底 trace。
if [[ -s "$TRACES_DIR/$SLUG.yaml" && "$TRACES_DIR/$SLUG.yaml" != "$TRACE_ABS" ]]; then
  cp "$TRACES_DIR/$SLUG.yaml" "$TRACE_ABS"
fi

mkdir -p "$TRACES_DIR"
python3 - "$PARTIAL_FILE" "$SESSION_ID" "$EVAL_MODEL_ID" <<'PY'
import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(
    json.dumps({"harness_session": sys.argv[2], "model_id": sys.argv[3]}, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
PY

cat "$WORK/report.md"
