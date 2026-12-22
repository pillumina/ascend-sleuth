#!/bin/sh
# ascend-sleuth 安装壳：只负责把仓拿到手，然后转调仓内 scripts/install.py。
# 真正的安装逻辑（使能 skills、体检、更新）都在 scripts/install.py 里，这里不重复。
#
# 用法：
#   curl -fsSL https://raw.githubusercontent.com/pillumina/ascend-sleuth/main/install.sh | sh -s -- [--dir <目录>] [--repo <git 地址>] [--ref <分支或标签>] [--no-update] [--no-doctor]
#   或下载后执行：sh install.sh --dir ~/ascend-sleuth
#
# 默认装到 ~/ascend-sleuth（不带点，文件管理器里看得见）。目录已经是检出时不重新 clone，直接跑安装（等于更新）；
# 目录存在但不是检出时报错退出，不动里面任何东西。
#
# 变量一律写 ${VAR}：bash 3.2 等老 shell 会把紧跟变量名的非 ASCII 字节并进变量名，
# 「$DIR（跳过 clone）」这种写法在那些 shell 上直接 unbound variable。
set -eu

usage() {
  cat <<'EOF'
用法：sh install.sh [--dir <目录>] [--repo <git 地址>] [--ref <分支或标签>] [--no-update] [--no-doctor] [--no-plugins]

  --dir        装到哪里，默认 ~/ascend-sleuth（也可用环境变量 SLEUTH_INSTALL_DIR）
  --repo       仓地址，默认上游（也可用 SLEUTH_INSTALL_REPO）；团队 fork 填自己的
  --ref        要检出的分支或标签，默认远端默认分支（也可用 SLEUTH_INSTALL_REF）
  --no-update  不 git pull，只做使能、装 DSH 插件与体检（转给 scripts/install.py）
  --no-doctor  跳过体检（转给 scripts/install.py）
  --no-plugins 跳过 DSH 插件这一步（转给 scripts/install.py）
EOF
}

REPO_URL="${SLEUTH_INSTALL_REPO:-https://github.com/pillumina/ascend-sleuth.git}"
REF="${SLEUTH_INSTALL_REF:-}"
DIR="${SLEUTH_INSTALL_DIR:-$HOME/ascend-sleuth}"
PASSTHROUGH=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) [ $# -ge 2 ] && [ -n "$2" ] || { echo "--dir 缺少取值（看 --help）" >&2; exit 2; }; DIR="$2"; shift 2 ;;
    --repo) [ $# -ge 2 ] && [ -n "$2" ] || { echo "--repo 缺少取值（看 --help）" >&2; exit 2; }; REPO_URL="$2"; shift 2 ;;
    --ref) [ $# -ge 2 ] && [ -n "$2" ] || { echo "--ref 缺少取值（看 --help）" >&2; exit 2; }; REF="$2"; shift 2 ;;
    --no-update|--no-doctor|--no-plugins) PASSTHROUGH="${PASSTHROUGH} $1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "不认识的参数：${1}（看 --help）" >&2; exit 2 ;;
  esac
done

if ! command -v git >/dev/null 2>&1; then
  echo "本机没有 git：clone 与后续更新都要它，先装 git 再重跑。" >&2
  exit 2
fi

if [ -f "${DIR}/scripts/install.py" ]; then
  echo "已存在检出：${DIR}（跳过 clone，直接安装 / 更新）"
elif [ -e "${DIR}" ]; then
  echo "${DIR} 已存在但不是 ascend-sleuth 检出（缺 scripts/install.py），未改动。" >&2
  echo "换一个目录（--dir），或先把它移走。" >&2
  exit 2
else
  echo "clone ${REPO_URL} → ${DIR}"
  if [ -n "${REF}" ]; then
    git clone --branch "${REF}" "${REPO_URL}" "${DIR}"
  else
    git clone "${REPO_URL}" "${DIR}"
  fi
fi

PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 &&
     "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done

if [ -z "${PY}" ]; then
  echo "本机没有可用的 Python 3（试过 python3 与 python）：先装 Python 3，再跑 python3 \"${DIR}/scripts/install.py\"。" >&2
  exit 2
fi

# PASSTHROUGH 只含不带取值的开关，按词拆开是有意的。
# shellcheck disable=SC2086
exec "${PY}" "${DIR}/scripts/install.py" ${PASSTHROUGH}
