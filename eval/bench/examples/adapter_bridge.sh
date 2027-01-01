#!/usr/bin/env bash
# 把 bench 的 cmd 后端接到 scripts/agent_adapter.py（stage runner 的 SLEUTH_* 协议）上。
#
# 用法（以 inference-v1 的完整诊断组为例，agent 经隔离启动器 dsh_isolated.sh 跑 dsh）：
#   SLEUTH_AGENT_CMD='["bash", "<repo>/eval/bench/examples/dsh_isolated.sh"]' \
#   python3 scripts/eval_bench/run_task.py run --task inference-sleuth-vs-bare --arm full --backend cmd \
#     --cmd "bash <repo>/eval/bench/examples/adapter_bridge.sh command" --model-id <模型标识> \
#     --timeout-s 600 --concurrency 1 --reasoning-effort <档位> --max-tokens <上限>
# 维护入口：bash <repo>/eval/bench/examples/adapter_bridge.sh slug <工作目录> 打印该目录对应的 dsh
# 会话子树目录名（own_session_slug），供测试断言与共享机器上人工核对 ~/.dsh/sessions/ 的目录名。
#
# 环境变量（由 bench 运行器透出）：
#   EVAL_SLEUTH_DIR            逐题剥离沙箱根（必需；缺失就退 125，不回退到桥所在检出）
#   EVAL_MODEL_ID              --model-id 的值（必需；缺失就退 125）
#   EVAL_TRACE                 过程记录路径；建单命令写在 $(dirname "$EVAL_TRACE") 下，本题目录也取这里
#   EVAL_TIMEOUT_S             agent_adapter.py 的被测对象超时（运行器设为 --timeout-s 减 30 秒，留出回写时间）
#   EVAL_SLEUTH_SOURCE_ROOT    剥离前的源检出根（--sleuth-root），与 $MAIN_CHECKOUT 一起做读隔离
#   EVAL_REASONING_EFFORT / EVAL_MAX_TOKENS  预算参数，原样透给隔离启动器，不设默认值
#   EVAL_LLM_UPSTREAM（默认 open.bigmodel.cn）/ EVAL_LLM_UPSTREAM_PORT（默认 443）/ EVAL_LLM_PROXY_PATH
#                              （默认 /api/coding/paas/v4）  本地反代转发的唯一上游
#
# 桥做四件事：把题面与建单命令写进 $WORK/prompt.md；SLEUTH_AGENT_CMD 指向 dsh_isolated.sh 时起本地反代
# （llm_proxy.py，随机端口，退出时关掉）并生成 Seatbelt profile，导出 EVAL_SANDBOX_PROFILE / EVAL_LLM_PROXY_BASE /
# EVAL_DSH_OVERLAY 让启动器消费；agent 退出后取会话号（先看本题会话子树，退回会话目录差集，见 detect_session），
# 写 run_meta_partial.json；跑后审计会话日志里的联网动作（二道防线）。
#
# 回传：逐题的 harness_session 与 model_id 写到 $(dirname "$EVAL_TRACE")/run_meta_partial.json，另带
# network_policy（kernel-isolated / audit-enforced）、blocked_attempts（被拦住的联网尝试数）与
# network_audit {violations, blocked_attempts, examples, blocked_examples}。审计按失败关闭口径
# （见 runner.audit_session_events）：kernel-isolated 下只有配对结果证明被拦住且没拿到内容才不算
# 违规，其余尝试（结果缺失、退出码 0、长输出、带载荷）与 audit-enforced 下的一切尝试都计违规，
# violations > 0 时另写 network_violation: true。被测对象超时（agent_adapter.py
# 留下 agent_timeout 标记或退 124）仍回传已有 trace
# 与会话号并写 budget_exhausted: true，桥以 124 退出。桥自身失败写 {"bridge_failed": true, "reason": ...}
# 并退 125（避开 124），stdout 保持为空。
set -euo pipefail

# 本题工作目录对应的 dsh 会话子树目录名（slug），detect_session 用它匹配本题子树。规则按本机
# ~/.dsh/sessions/ 下现有目录核对（ls ~/.dsh/sessions | head 可复核）：去掉路径开头的 "/"，把其余
# "/" 换成 "-"，两端各补两个 "-"；"." 等其余字符原样保留：
#   /Users/x/a/b/sleuth-asof → --Users-x-a-b-sleuth-asof--
#   /Users/daisy/.dsh/im → --Users-daisy-.dsh-im--（.dsh 里的点不动；两端都是两个 "-"）
#   /private/var/folders/.../T/tmp.GJtvViBdvw → --private-var-folders-...-T-tmp.GJtvViBdvw--
# 工作目录取 $SLEUTH_ROOT（本题剥离沙箱根）的真实路径：agent_adapter.py 以 cwd=SLEUTH_ROOT 起 agent，
# 进程 getcwd() 拿到的是解析过符号链接的物理路径（macOS 上 /tmp 解析成 /private/tmp，现有会话目录名
# 都以 /private 开头），这里取 realpath 对齐；对不上时只退化成全量差集逻辑，不改变其余行为。
own_session_slug() {
  if [[ -z "${1:-}" ]]; then
    return 0
  fi
  python3 - "$1" <<'PY'
import os, sys
print("--" + os.path.realpath(sys.argv[1]).lstrip("/").replace("/", "-") + "--")
PY
}

AGENT="${1:?usage: adapter_bridge.sh <echo|claude|dsh|command|slug>}"
if [[ "$AGENT" == "slug" ]]; then
  own_session_slug "${2:?usage: adapter_bridge.sh slug <工作目录>}"
  exit 0
fi
WORK="$(mktemp -d)"
PROXY_PID=""
cleanup() {
  if [[ -n "$PROXY_PID" ]]; then
    kill "$PROXY_PID" 2>/dev/null || true
    wait "$PROXY_PID" 2>/dev/null || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

# 轨迹目录先定下来：失败路径也要能写 run_meta_partial.json。
if [[ -n "${EVAL_TRACE:-}" ]]; then
  TRACE_ABS="$(python3 -c 'import os,sys; print(os.path.abspath(sys.argv[1]))' "$EVAL_TRACE")"
else
  TRACE_ABS="$WORK/trace.yaml"
fi
TRACES_DIR="$(dirname "$TRACE_ABS")"
PARTIAL_FILE="$TRACES_DIR/run_meta_partial.json"
CASE_DIR="$TRACES_DIR"
# 同一目录续跑（--append）时上一次的 partial 还在：先删掉，免得把旧的 bridge_failed 当成这次的。
rm -f "$PARTIAL_FILE" 2>/dev/null || true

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
py_runner() {
  PYTHONPATH="${MAIN_CHECKOUT}/scripts${PYTHONPATH:+:${PYTHONPATH}}" python3 "$@"
}
SLEUTH_DIR_ABS="$(abs_path "$EVAL_SLEUTH_DIR")"
CASE_ID="${EVAL_CASE_ID:-bridge-case}"
SANITIZED_CASE="$(printf '%s' "$CASE_ID" | tr -c 'A-Za-z0-9._-' '-')"
SLUG="$(date +%Y-%m-%d)-eval-${SANITIZED_CASE}"
BUILD_CMD="python3 \"${MAIN_CHECKOUT}/scripts/trace_begin.py\" --slug \"${SLUG}\" --repo \"${SLEUTH_DIR_ABS}\" --no-sync --traces-dir \"${TRACES_DIR}\" --model \"${EVAL_MODEL_ID}\""

# 隔离插件只在 agent 命令是 dsh_isolated.sh 时才接：反代、profile 与 EVAL_* 变量都由启动器消费。
export SLEUTH_AGENT_CMD="${SLEUTH_AGENT_CMD:-[]}"
ISOLATED=0
if python3 -c '
import json, os, sys
try:
    cmd = json.loads(os.environ.get("SLEUTH_AGENT_CMD", "[]"))
except ValueError:
    sys.exit(1)
sys.exit(0 if isinstance(cmd, list) and any(str(x).rsplit("/", 1)[-1] == "dsh_isolated.sh" for x in cmd) else 1)
'; then
  ISOLATED=1
fi
NETWORK_POLICY="audit-enforced"
DSH_HOME_ABS="$(abs_path "${DSH_HOME:-$HOME/.dsh}")"

# 联网命令快速失败：清掉代理变量，不让 git 读全局与系统配置。
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy NO_PROXY no_proxy 2>/dev/null || true
export GIT_CONFIG_GLOBAL="/dev/null" GIT_CONFIG_NOSYSTEM="1" GIT_TERMINAL_PROMPT="0"

if [[ "$ISOLATED" -eq 1 ]]; then
  if [[ "$(uname -s)" != "Darwin" || ! -x /usr/bin/sandbox-exec ]]; then
    write_bridge_failure "network isolation needs macOS /usr/bin/sandbox-exec; refusing to run unisolated"
  fi
  NETWORK_POLICY="kernel-isolated"
  PROXY_PORTFILE="$WORK/proxy.port"
  python3 "$SCRIPT_DIR/llm_proxy.py" "$PROXY_PORTFILE" "${EVAL_LLM_UPSTREAM:-open.bigmodel.cn}" "${EVAL_LLM_UPSTREAM_PORT:-443}" </dev/null >"$WORK/proxy.log" 2>&1 &
  PROXY_PID=$!
  for _ in $(seq 1 100); do
    if [[ -s "$PROXY_PORTFILE" ]]; then
      break
    fi
    if ! kill -0 "$PROXY_PID" 2>/dev/null; then
      write_bridge_failure "llm_proxy exited early: $(tail -c 300 "$WORK/proxy.log" 2>/dev/null || true)"
    fi
    sleep 0.1
  done
  if [[ ! -s "$PROXY_PORTFILE" ]]; then
    write_bridge_failure "llm_proxy did not report a port"
  fi
  PROXY_PORT="$(tr -d '[:space:]' <"$PROXY_PORTFILE")"
  # 运行报告根：本题目录若在 eval-reports/ 下就整体禁读（其他运行也不给看），否则取本题目录的上两级。
  REPORTS_ROOT="$(python3 -c '
import os, sys
case = os.path.realpath(sys.argv[1])
p = case
while True:
    if os.path.basename(p) == "eval-reports":
        print(p)
        break
    parent = os.path.dirname(p)
    if parent == p:
        print(os.path.dirname(os.path.dirname(case)))
        break
    p = parent
' "$CASE_DIR")"
  SOURCE_ROOTS=("$MAIN_CHECKOUT")
  if [[ -n "${EVAL_SLEUTH_SOURCE_ROOT:-}" && "$(abs_path "$EVAL_SLEUTH_SOURCE_ROOT")" != "$(abs_path "$MAIN_CHECKOUT")" ]]; then
    SOURCE_ROOTS+=("$(abs_path "$EVAL_SLEUTH_SOURCE_ROOT")")
  fi
  py_runner - "$WORK/iso.sb" "$PROXY_PORT" "$CASE_DIR" "$DSH_HOME_ABS" "$REPORTS_ROOT" "$SLEUTH_DIR_ABS" "${SOURCE_ROOTS[@]}" <<'PY'
import sys
from pathlib import Path
from eval_bench import runner

out, port, case_dir, dsh_home, reports_root, sleuth_dir, *source_roots = sys.argv[1:]
Path(out).write_text(
    runner.sandbox_profile(
        proxy_port=int(port),
        case_dir=case_dir,
        dsh_home=dsh_home,
        source_roots=source_roots,
        reports_root=reports_root or None,
        sleuth_dir=sleuth_dir or None,
    ),
    encoding="utf-8",
)
PY
  export EVAL_SANDBOX_PROFILE="$WORK/iso.sb"
  export EVAL_LLM_PROXY_BASE="http://127.0.0.1:${PROXY_PORT}${EVAL_LLM_PROXY_PATH:-/api/coding/paas/v4}"
  export EVAL_LLM_PROVIDER="${EVAL_LLM_PROVIDER:-zai-coding-cn}"
  export EVAL_LLM_API_KEY_ENV="${EVAL_LLM_API_KEY_ENV:-ZAI_CODING_CN_API_KEY}"
  # 覆盖文件必须落在本题目录内（它在被禁读的树上，只有本题目录放行）。
  export EVAL_DSH_OVERLAY="$CASE_DIR/dsh-iso.${SANITIZED_CASE}.patch.yml"
fi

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

# 会话号：先看本题会话子树——起 agent 前后的新增目录里，父目录名等于本题 agent 工作目录 dsh slug 的
# session-<uuid>；子树里没有或不止一个候选时，退回原来的「全量差集且唯一」；仍不唯一就把候选父目录名
# 写到 stderr 并输出空（调用方写 bridge_failed 退 125）。slug 由 own_session_slug 计算，规则与核对
# 例子见其头注。
detect_session() {
  local own_slug
  own_slug="$(own_session_slug "$SLEUTH_ROOT")"
  OWN_SLUG="$own_slug" BEFORE="$BEFORE_SESSIONS" AFTER="$(snapshot_sessions)" python3 - <<'PY'
import os, re, sys
before = {p for p in os.environ.get("BEFORE", "").splitlines() if p}
after = [p for p in os.environ.get("AFTER", "").splitlines() if p and p not in before]
sid_re = re.compile(r"^(?:session-)?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# (父目录名, 规范化后的会话目录名) 对；裸 uuid 目录名统一成 session-<uuid>。
pairs = set()
for p in after:
    name = os.path.basename(p)
    if name.startswith("session-") or sid_re.match(name):
        pairs.add((os.path.basename(os.path.dirname(p)), name if name.startswith("session-") else "session-" + name))
own_slug = os.environ.get("OWN_SLUG", "")
own = sorted({name for parent, name in pairs if parent == own_slug})
if len(own) == 1:
    print(own[0])
    raise SystemExit(0)
names = sorted({name for _, name in pairs})
if len(names) != 1:
    parents = sorted({parent for parent, _ in pairs})
    sys.stderr.write("candidate parent dirs: " + (", ".join(parents) if parents else "(none)") + "\n")
    raise SystemExit(0)
print(names[0])
PY
}
copy_trace() {
  # trace_begin 按 slug 写 <traces-dir>/<slug>.yaml；把这份真实轨迹落到 EVAL_TRACE，覆盖 adapter 的兜底 trace。
  if [[ -s "$TRACES_DIR/$SLUG.yaml" && "$TRACES_DIR/$SLUG.yaml" != "$TRACE_ABS" ]]; then
    cp "$TRACES_DIR/$SLUG.yaml" "$TRACE_ABS"
  fi
}
find_session_dir() {
  if [[ -z "${SESSION_ID:-}" || ! -d "$SESSIONS_ROOT" ]]; then
    return 0
  fi
  find "$SESSIONS_ROOT" -mindepth 1 -maxdepth 2 -type d -name "$SESSION_ID" -print -quit 2>/dev/null || true
}
network_audit_json() {
  py_runner - "$(find_session_dir)" "$NETWORK_POLICY" <<'PY'
import json, sys
from eval_bench import runner

session_dir = sys.argv[1] if len(sys.argv) > 1 else ""
policy = sys.argv[2] if len(sys.argv) > 2 else "audit-enforced"
if not session_dir:
    print(json.dumps({"scanned": False, "reason": "session directory not found", "violations": 0, "examples": [], "blocked_attempts": 0, "blocked_examples": []}))
else:
    print(json.dumps(runner.audit_session_network(session_dir, network_policy=policy), ensure_ascii=False))
PY
}
write_partial() {
  # $1 是要并入 partial 的额外 JSON 对象（例如 {"budget_exhausted": true}）。
py_runner - "$PARTIAL_FILE" "${SESSION_ID:-}" "$EVAL_MODEL_ID" "$NETWORK_POLICY" "$1" "$2" <<'PY'
import json, sys
from pathlib import Path
out, session_id, model_id, policy, extra_json, audit_json = sys.argv[1:7]
audit = json.loads(audit_json)
partial = {"harness_session": session_id or None, "model_id": model_id, "network_policy": policy}
partial.update(json.loads(extra_json))
partial["network_audit"] = audit
partial["blocked_attempts"] = int(audit.get("blocked_attempts") or 0)
if audit.get("violations", 0) > 0:
    partial["network_violation"] = True
Path(out).parent.mkdir(parents=True, exist_ok=True)
Path(out).write_text(json.dumps(partial, ensure_ascii=False) + "\n", encoding="utf-8")
PY
}

# 预算耗尽一支：被测对象超时（adapter 留下 agent_timeout 标记或退 124）仍回传已有 trace 与会话号。
TIMEOUT_MARKER="$WORK/agent_timeout"
if [[ -f "$TIMEOUT_MARKER" || "$ADAPTER_RC" -eq 124 ]]; then
  SESSION_ID="$(detect_session)"
  copy_trace
  AUDIT_JSON="$(network_audit_json)"
  mkdir -p "$TRACES_DIR"
  write_partial '{"budget_exhausted": true}' "$AUDIT_JSON"
  exit 124
fi

# 启动器自身失败（例如非 macOS 没有 sandbox-exec）会先写 bridge_failed 再退 125：照 125 回传，不转成 adapter 的 2。
if [[ -f "$PARTIAL_FILE" ]] && python3 -c '
import json, sys
try:
    sys.exit(0 if json.load(open(sys.argv[1], encoding="utf-8")).get("bridge_failed") else 1)
except (OSError, ValueError):
    sys.exit(1)
' "$PARTIAL_FILE"; then
  exit 125
fi
if [[ "$ADAPTER_RC" -ne 0 ]]; then
  exit "$ADAPTER_RC"
fi

SESSION_ID="$(detect_session 2>"$WORK/session_detect.err")"
if [[ -z "$SESSION_ID" ]]; then
  DETAIL="$(cat "$WORK/session_detect.err" 2>/dev/null || true)"
  write_bridge_failure "missing DSH session id: no unique new session directory under $SESSIONS_ROOT${DETAIL:+; $DETAIL}"
fi
copy_trace
AUDIT_JSON="$(network_audit_json)"
mkdir -p "$TRACES_DIR"
write_partial '{}' "$AUDIT_JSON"

cat "$WORK/report.md"
