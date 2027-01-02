#!/usr/bin/env bash
# 隔离启动器：完整诊断组的 agent 命令。把 dsh 放进 macOS Seatbelt 里跑，网络只放行到桥起的本地反代端口。
#
# 用法：由 eval/bench/examples/adapter_bridge.sh 经 SLEUTH_AGENT_CMD 启动（不要直接调）：
#   SLEUTH_AGENT_CMD='["bash", "<repo>/eval/bench/examples/dsh_isolated.sh"]'
# prompt 由 scripts/agent_adapter.py 追加为最后一个参数：bash dsh_isolated.sh "<prompt>"
#
# 环境变量（桥导出；见 adapter_bridge.sh 头注）：
#   EVAL_SANDBOX_PROFILE   Seatbelt 规则文件（必需）
#   EVAL_LLM_PROXY_BASE    本地反代的 baseURL，如 http://127.0.0.1:<port>/api/coding/paas/v4（必需）
#   EVAL_LLM_PROVIDER      pi-ai provider 名（默认 zai-coding-cn）
#   EVAL_LLM_API_KEY_ENV   存模型密钥的环境变量名（默认 ZAI_CODING_CN_API_KEY；调用方须在被测环境里给出，反代只转发不解析）
#   EVAL_MODEL_ID          模型条目 id（必需）
#   EVAL_REASONING_EFFORT  思考强度，可空；空则不写 reasoningEffort
#   EVAL_MAX_TOKENS        每次请求的输出上限，可空；空则不写 maxTokens
#   EVAL_DSH_OVERLAY       覆盖文件输出路径，必须是本题目录内的路径（必需）
#   SLEUTH_DSH_BIN         dsh 可执行文件；默认 PATH 上的 dsh，再退到应用包内路径
#
# 覆盖文件做四件事：插入一个 provider 指向反代（baseURL）并带模型条目（maxTokens），禁用 web 插件，
# 给 agent-default-model 指定 provider / model / reasoningEffort。最后 exec sandbox-exec，不静默降级：
# 非 macOS 或没有 /usr/bin/sandbox-exec 时写 bridge_failed 并退 125。
set -euo pipefail

PROMPT="${1:?usage: dsh_isolated.sh <prompt>}"

fail_125() {
  local reason="$1"
  local trace="${EVAL_TRACE:-${SLEUTH_TRACE:-}}"
  if [[ -n "$trace" ]]; then
    local partial
    partial="$(dirname "$trace")/run_meta_partial.json"
    mkdir -p "$(dirname "$trace")" 2>/dev/null || true
    python3 - "$partial" "$reason" <<'PY' >/dev/null 2>&1 || true
import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(
    json.dumps({"bridge_failed": True, "reason": sys.argv[2]}, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
PY
  fi
  echo "dsh_isolated: $reason" >&2
  exit 125
}

if [[ "$(uname -s)" != "Darwin" || ! -x /usr/bin/sandbox-exec ]]; then
  fail_125 "network isolation needs macOS /usr/bin/sandbox-exec; refusing to run unisolated"
fi
if [[ -z "${EVAL_SANDBOX_PROFILE:-}" || ! -f "${EVAL_SANDBOX_PROFILE:-}" ]]; then
  fail_125 "missing EVAL_SANDBOX_PROFILE (adapter_bridge.sh generates it)"
fi
if [[ -z "${EVAL_LLM_PROXY_BASE:-}" ]]; then
  fail_125 "missing EVAL_LLM_PROXY_BASE"
fi
if [[ -z "${EVAL_MODEL_ID:-}" ]]; then
  fail_125 "missing EVAL_MODEL_ID"
fi
if [[ -z "${EVAL_DSH_OVERLAY:-}" ]]; then
  fail_125 "missing EVAL_DSH_OVERLAY"
fi
KEY_ENV="${EVAL_LLM_API_KEY_ENV:-ZAI_CODING_CN_API_KEY}"
if [[ -z "${!KEY_ENV:-}" ]]; then
  fail_125 "model key env $KEY_ENV is empty; export it in the contestant environment"
fi
if [[ -n "${EVAL_MAX_TOKENS:-}" ]] && ! [[ "$EVAL_MAX_TOKENS" =~ ^[1-9][0-9]*$ ]]; then
  fail_125 "EVAL_MAX_TOKENS must be a positive integer, got '$EVAL_MAX_TOKENS'"
fi

DSH="${SLEUTH_DSH_BIN:-}"
if [[ -z "$DSH" ]]; then
  DSH="$(command -v dsh 2>/dev/null || true)"
fi
if [[ -z "$DSH" || ! -x "$DSH" ]]; then
  DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
fi
if [[ -z "$DSH" || ! -x "$DSH" ]]; then
  fail_125 "dsh not found; set SLEUTH_DSH_BIN"
fi

OVERLAY_DIR="$(dirname "$EVAL_DSH_OVERLAY")"
mkdir -p "$OVERLAY_DIR"
python3 - "$EVAL_DSH_OVERLAY" "$KEY_ENV" "${EVAL_LLM_PROVIDER:-zai-coding-cn}" "$EVAL_LLM_PROXY_BASE" \
  "$EVAL_MODEL_ID" "${EVAL_REASONING_EFFORT:-}" "${EVAL_MAX_TOKENS:-}" <<'PY'
import json
import sys
from pathlib import Path

out, key_env, provider, base_url, model_id, effort, max_tokens = sys.argv[1:8]


def q(value: str) -> str:
    # JSON 字符串是合法的 YAML 双引号标量，省掉一层转义判断。
    return json.dumps(str(value), ensure_ascii=False)


lines = [
    "- insert:",
    f"    - id: {q('eval-provider-' + provider)}",
    "      name: '@deepseek-ai/dsh-llm-pi-ai/provider'",
    "      config:",
    f"        apiKeyEnv: {q(key_env)}",
    f"        provider: {q(provider)}",
    f"        baseURL: {q(base_url)}",
    "        models:",
    f"          - id: {q(model_id)}",
    f"            name: {q(model_id)}",
    "            input: [text, image]",
]
if max_tokens:
    lines.append(f"            maxTokens: {int(max_tokens)}")
lines += [
    "- id: web",
    "  disabled: true",
    "- id: agent-default-model",
    "  config:",
    f"    provider: {q(provider)}",
    f"    model: {q(model_id)}",
]
if effort:
    lines.append(f"    reasoningEffort: {q(effort)}")
Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

exec /usr/bin/sandbox-exec -f "$EVAL_SANDBOX_PROFILE" "$DSH" --profile headless --patch "$EVAL_DSH_OVERLAY" \
  --permission-mode danger-full-access --approval-policy never "$PROMPT"
