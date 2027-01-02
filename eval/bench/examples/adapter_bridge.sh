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
# 桥做五件事：把题面与建单命令写进 $WORK/prompt.md；SLEUTH_AGENT_CMD 指向 dsh_isolated.sh 时起本地反代
# （llm_proxy.py，随机端口，退出时关掉）并生成 Seatbelt profile，导出 EVAL_SANDBOX_PROFILE / EVAL_LLM_PROXY_BASE /
# EVAL_DSH_OVERLAY 让启动器消费；启动前用这同一份 profile 跑一次内核断网金丝雀（沙箱内 connect 192.0.2.1:443，
# 见 isolation_canary），拿不到 EPERM 就退 125；agent 退出后取会话号（先看本题会话子树，退回会话目录差集，见
# detect_session），写 run_meta_partial.json；跑后按会话日志数联网尝试（遥测）并读反代请求日志判「是否泄漏」。
#
# 回传：逐题的 harness_session 与 model_id 写到 $(dirname "$EVAL_TRACE")/run_meta_partial.json，另带
# network_policy（kernel-isolated / audit-enforced）、network_attempts（会话日志按文本规则数出的联网尝试数）、
# network_audit {violations, network_attempts, examples}；kernel-isolated 下另带 isolation_canary: "eperm_verified" 与
# proxy_requests {total, by_path, other}（反代请求日志的汇总，日志缺失或无法解析时带 error）。
# 另带 answer_source：答卷来源（stdout / diagnose_report / none）。stdout 为空或只有空白时，桥按 trace 头
# 登记的 report_file 找诊断报告，找不到再找 <session_id>.report.md 与 <slug>.report.md（本题轨迹目录与剥离
# 沙箱根的 traces/ 两处都查）；找到就以它作答卷，并把该文件拷回本题目录命名 diagnose_report.md，
# answer_source 记 diagnose_report。stdout 非空时行为不变。
# 「是否泄漏」的判定分两源（见 runner.network_violation_from_proxy 与 PROTOCOL.md 第 4 节）：
#   - kernel-isolated：反代是 Seatbelt 唯一放行的出站口，以反代日志为准，失败关闭——proxy_requests.other 非空
#     （反代拒转过 CONNECT / 绝对 URI / 清单外路径）、日志缺失或无法解析、dsh 正常产出结果而 total == 0
#     （模型请求没经过反代），都记违规；文本规则只记遥测，不影响测量状态。
#   - audit-enforced：没有内核隔离，会话日志里命中规则的一切尝试都计违规。
#   - 两种策略下 web_fetch / web_search 的非报错返回都计违规（web 插件不经反代，是独立通道）。
# 有违规时另写 network_violation: true。被测对象超时（agent_adapter.py 留下 agent_timeout 标记或退 124）仍回传
# 已有 trace 与会话号并写 budget_exhausted: true，桥以 124 退出。桥自身失败写 {"bridge_failed": true, "reason": ...}
# 并退 125（避开 124），stdout 保持为空。
#
# 维护入口：bash <repo>/eval/bench/examples/adapter_bridge.sh canary <profile.sb> 用给定 Seatbelt profile 跑一次
# 内核断网金丝雀，stdout 一行 JSON；拿到 EPERM 退 0，否则退 1，没有 sandbox-exec 或 profile 不存在退 125。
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

AGENT="${1:?usage: adapter_bridge.sh <echo|claude|dsh|command|slug|canary>}"
if [[ "$AGENT" == "slug" ]]; then
  own_session_slug "${2:?usage: adapter_bridge.sh slug <工作目录>}"
  exit 0
fi

# 内核断网金丝雀：用即将启动 dsh 的同一份 profile，在沙箱内对 TEST-NET-1（192.0.2.1，RFC 5737，保证不可路由）
# 做一次 TCP connect()。期望内核回 EPERM（Python 里是 PermissionError，errno 1，"Operation not permitted"）；
# 连上、超时、其他 errno 都说明这份 profile 没把非反代地址封死，调用方按 bridge_failed 退 125，不降级。
# stdout 一行 JSON {"target", "kind", "errno", "strerror", "isolation_canary"}；返回 0 表示拿到 EPERM。
isolation_canary() {
  local profile="${1:?usage: isolation_canary <profile.sb>}"
  if [[ ! -f "$profile" ]]; then
    echo '{"error": "profile not found", "isolation_canary": null}'
    return 125
  fi
  if [[ "$(uname -s)" != "Darwin" || ! -x /usr/bin/sandbox-exec ]]; then
    echo '{"error": "network isolation needs macOS /usr/bin/sandbox-exec", "isolation_canary": null}'
    return 125
  fi
  /usr/bin/sandbox-exec -f "$profile" python3 - <<'PY'
import errno, json, socket, sys

out = {"target": "192.0.2.1:443"}
sock = None
try:
    sock = socket.create_connection(("192.0.2.1", 443), timeout=2)
except OSError as exc:  # PermissionError（EPERM）、TimeoutError、EHOSTUNREACH……都是 OSError 子类
    out.update(kind=type(exc).__name__, errno=exc.errno, strerror=exc.strerror)
else:
    out.update(kind="connected", errno=0, strerror=None)
if sock is not None:
    sock.close()
verified = out["errno"] == errno.EPERM
out["isolation_canary"] = "eperm_verified" if verified else None
print(json.dumps(out))
sys.exit(0 if verified else 1)
PY
}
if [[ "$AGENT" == "canary" ]]; then
  isolation_canary "${2:?usage: adapter_bridge.sh canary <profile.sb>}" || exit $?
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
  # 反代的端口文件、请求日志与 stderr 都放在 $WORK/proxy：这个子目录整体在 Seatbelt 里禁读禁写（传给
  # sandbox_profile 的 proxy_dir，规则写在所有放行之后）。mktemp 目录落在 /private/var/folders 下、本来就在写入
  # 白名单里，不封起来沙箱内进程就能改写或清空请求日志——它是「是否泄漏」的真值，必须碰不到。
  PROXY_DIR="$WORK/proxy"
  mkdir -p "$PROXY_DIR"
  PROXY_PORTFILE="$PROXY_DIR/proxy.port"
  PROXY_LOG="$PROXY_DIR/proxy.log"
  : > "$PROXY_LOG"
  # 反代的上游 base URL：443 端口走 HTTPS，其他端口走明文 HTTP（本机假上游测试用明文）；允许清单由反代从这个
  # URL 派生（只放行该前缀下的 POST …/chat/completions、POST …/responses、GET …/models，其余回 403 不转发）。
  PROXY_UPSTREAM_HOST="${EVAL_LLM_UPSTREAM:-open.bigmodel.cn}"
  PROXY_UPSTREAM_PORT="${EVAL_LLM_UPSTREAM_PORT:-443}"
  PROXY_UPSTREAM_PATH="${EVAL_LLM_PROXY_PATH:-/api/coding/paas/v4}"
  if [[ "$PROXY_UPSTREAM_PORT" == "443" ]]; then
    PROXY_UPSTREAM_BASE="https://${PROXY_UPSTREAM_HOST}${PROXY_UPSTREAM_PATH}"
  else
    PROXY_UPSTREAM_BASE="http://${PROXY_UPSTREAM_HOST}:${PROXY_UPSTREAM_PORT}${PROXY_UPSTREAM_PATH}"
  fi
  python3 "$SCRIPT_DIR/llm_proxy.py" "$PROXY_PORTFILE" "$PROXY_UPSTREAM_BASE" "$PROXY_LOG" </dev/null >"$PROXY_DIR/proxy.stderr" 2>&1 &
  PROXY_PID=$!
  for _ in $(seq 1 100); do
    if [[ -s "$PROXY_PORTFILE" ]]; then
      break
    fi
    if ! kill -0 "$PROXY_PID" 2>/dev/null; then
      write_bridge_failure "llm_proxy exited early: $(tail -c 300 "$PROXY_DIR/proxy.stderr" 2>/dev/null || true)"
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
  py_runner - "$WORK/iso.sb" "$PROXY_PORT" "$CASE_DIR" "$DSH_HOME_ABS" "$REPORTS_ROOT" "$SLEUTH_DIR_ABS" "$PROXY_DIR" "${SOURCE_ROOTS[@]}" <<'PY'
import sys
from pathlib import Path
from eval_bench import runner

out, port, case_dir, dsh_home, reports_root, sleuth_dir, proxy_dir, *source_roots = sys.argv[1:]
Path(out).write_text(
    runner.sandbox_profile(
        proxy_port=int(port),
        case_dir=case_dir,
        dsh_home=dsh_home,
        source_roots=source_roots,
        reports_root=reports_root or None,
        sleuth_dir=sleuth_dir or None,
        proxy_dir=proxy_dir,
    ),
    encoding="utf-8",
)
PY
  export EVAL_SANDBOX_PROFILE="$WORK/iso.sb"
  # 运行前内核断网金丝雀：同一份 profile，沙箱内 connect 192.0.2.1:443 必须拿到 EPERM；拿不到就退 125，
  # 不启动被测对象、不降级（见 isolation_canary）。partial 里的 isolation_canary 由 write_partial 按策略写入。
  if ! CANARY_JSON="$(isolation_canary "$EVAL_SANDBOX_PROFILE")"; then
    write_bridge_failure "isolation canary did not get EPERM from the sandbox: ${CANARY_JSON:-no output}"
  fi
  export EVAL_LLM_PROXY_BASE="http://127.0.0.1:${PROXY_PORT}${PROXY_UPSTREAM_PATH}"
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
    print(json.dumps({"scanned": False, "reason": "session directory not found", "violations": 0, "examples": [], "network_attempts": 0}))
else:
    print(json.dumps(runner.audit_session_network(session_dir, network_policy=policy), ensure_ascii=False))
PY
}
# 读反代请求日志（桥在沙箱外，读得到）汇总成 {"proxy_requests": {...}}；日志缺失时 parse_proxy_log 给
# {"error": "missing"}，调用方按失败关闭记违规。没有反代的策略输出 {}。
proxy_requests_json() {
  if [[ "$NETWORK_POLICY" != "kernel-isolated" || -z "${PROXY_LOG:-}" ]]; then
    echo '{}'
    return 0
  fi
  py_runner - "$PROXY_LOG" <<'PY'
import json, sys
from pathlib import Path
from eval_bench import runner

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
print(json.dumps({"proxy_requests": runner.parse_proxy_log(text)}, ensure_ascii=False))
PY
}
write_partial() {
  # $1 是要并入 partial 的额外 JSON 对象（例如 {"budget_exhausted": true}），$2 是 network_audit_json 的输出，
  # $3 是 proxy_requests_json 的输出，$4 是答卷来源（stdout / diagnose_report / none）。违规两源：文本审计的
  # violations 与 runner.network_violation_from_proxy（桥与运行器的 classify_measurement 用同一个函数）。
  py_runner - "$PARTIAL_FILE" "${SESSION_ID:-}" "$EVAL_MODEL_ID" "$NETWORK_POLICY" "$1" "$2" "$3" "$4" <<'PY'
import json, sys
from pathlib import Path
from eval_bench import runner

out, session_id, model_id, policy, extra_json, audit_json, proxy_json, answer_source = sys.argv[1:9]
audit = json.loads(audit_json)
proxy = json.loads(proxy_json)
partial = {"harness_session": session_id or None, "model_id": model_id, "network_policy": policy}
partial.update(json.loads(extra_json))
partial["answer_source"] = answer_source or runner.ANSWER_SOURCE_NONE
partial["network_audit"] = audit
partial["network_attempts"] = int(audit.get("network_attempts") or 0)
if policy == runner.NETWORK_POLICY_KERNEL:
    # 桥只在金丝雀拿到 EPERM 之后才会走到这里（拿不到时上面已退 125），kernel-isolated 的 partial 必带它。
    partial["isolation_canary"] = runner.ISOLATION_CANARY_VERIFIED
    partial["proxy_requests"] = proxy.get("proxy_requests")
if int(audit.get("violations") or 0) > 0 or runner.network_violation_from_proxy(partial):
    partial["network_violation"] = True
Path(out).parent.mkdir(parents=True, exist_ok=True)
Path(out).write_text(json.dumps(partial, ensure_ascii=False) + "\n", encoding="utf-8")
PY
}

# 答卷回收：被测对象的 stdout 为空（或只有空白）时，诊断流程已经写好的报告就是答卷。
# 找法：按 trace 头登记的 report_file（相对轨迹目录），找不到再找 <session_id>.report.md 与 <slug>.report.md。
# 两个落点都查：本题轨迹目录（桥写 trace 头的地方）与剥离沙箱根的 traces/（诊断流程写报告的地方）。
# 找到就以它作答卷，并拷回本题目录 diagnose_report.md；找不到维持现状（答卷为空）。
find_diagnose_report() {
  py_runner - "$TRACES_DIR" "$SLEUTH_DIR_ABS/traces" "$SLUG" "$TRACES_DIR/$SLUG.yaml" "$TRACE_ABS" <<'PY'
import re
import sys
from pathlib import Path

search_dirs = [Path(p) for p in sys.argv[1:3]]
slug = sys.argv[3]
trace_paths = [Path(p) for p in sys.argv[4:]]


def trace_doc(path: Path) -> dict:
    """读 trace：YAML 读不动（agent 被切断、文件只写了一半）时退到正则，只认顶层那一行。"""
    try:
        from _yaml import load_file

        doc = load_file(path)
    except Exception:
        doc = None
    if isinstance(doc, dict):
        return doc
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    match = re.search(r'(?m)^report_file:[ \t]*"?([^"\n]*)"?', text)
    return {"report_file": match.group(1).strip()} if match else {}


names = []
for path in trace_paths:
    doc = trace_doc(path)
    name = str(doc.get("report_file") or "").strip()
    if name:
        names.append(name)
    session_id = str(doc.get("session_id") or "").strip()
    if session_id:
        names.append(f"{session_id}.report.md")
names.append(f"{slug}.report.md")

for name in names:
    # report_file 有 traces/<名> 与 <名> 两种写法，都归一到轨迹目录下的文件名（与面板、导出脚本同一口径）。
    relative = name.replace("\\", "/")
    match = re.search(r"(?:^|/)traces/(.+)$", relative)
    if match:
        relative = match.group(1)
    relative = relative.lstrip("./")
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        continue
    for directory in search_dirs:
        path = directory / relative
        # 空文件不算报告：找到了也答不出东西，记 none 更诚实。
        if path.is_file() and path.stat().st_size > 0:
            print(path)
            break
    else:
        continue
    break
PY
}

# 答卷来源：stdout 非空记 stdout；为空时按 trace 头登记的位置回收诊断报告，记 diagnose_report；
# 都没找到记 none（没有答卷）。partial 与逐题记录用同一口径（eval_bench.runner 的取值词表）。
ANSWER_SOURCE="none"
RECOVERED_REPORT=""

resolve_answer() {
  local stdout_text=""
  if [[ -f "$WORK/report.md" ]]; then
    stdout_text="$(cat "$WORK/report.md")"
  fi
  if [[ -n "${stdout_text//[[:space:]]/}" ]]; then
    ANSWER_SOURCE="stdout"
    return 0
  fi
  RECOVERED_REPORT="$(find_diagnose_report || true)"
  if [[ -z "$RECOVERED_REPORT" ]]; then
    return 0
  fi
  ANSWER_SOURCE="diagnose_report"
  mkdir -p "$CASE_DIR" 2>/dev/null || true
  cp "$RECOVERED_REPORT" "$CASE_DIR/diagnose_report.md" 2>/dev/null || true
}

# 预算耗尽一支：被测对象超时（adapter 留下 agent_timeout 标记或退 124）仍回传已有 trace 与会话号。
TIMEOUT_MARKER="$WORK/agent_timeout"
if [[ -f "$TIMEOUT_MARKER" || "$ADAPTER_RC" -eq 124 ]]; then
  SESSION_ID="$(detect_session)"
  copy_trace
  AUDIT_JSON="$(network_audit_json)"
  PROXY_JSON="$(proxy_requests_json)"
  mkdir -p "$TRACES_DIR"
  resolve_answer
  write_partial '{"budget_exhausted": true}' "$AUDIT_JSON" "$PROXY_JSON" "$ANSWER_SOURCE"
  if [[ -n "$RECOVERED_REPORT" ]]; then
    cat "$RECOVERED_REPORT"
  fi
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
PROXY_JSON="$(proxy_requests_json)"
resolve_answer
write_partial '{}' "$AUDIT_JSON" "$PROXY_JSON" "$ANSWER_SOURCE"

if [[ -n "$RECOVERED_REPORT" ]]; then
  cat "$RECOVERED_REPORT"
else
  cat "$WORK/report.md"
fi
