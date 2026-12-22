<#
.SYNOPSIS
  ascend-sleuth 安装壳：把仓拿到手，然后转调仓内 scripts/install.py。

.DESCRIPTION
  真正的安装逻辑（使能 skills、装 DSH 插件、体检、更新）都在 scripts/install.py 里，这里不重复。
  默认装到 $HOME\ascend-sleuth（不带点，资源管理器里看得见）。目录已经是检出时不重新 clone，直接跑安装（等于更新）；
  目录存在但不是检出时报错退出，不动里面任何东西。

  用法（一条命令，支持带参数）：
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/pillumina/ascend-sleuth/main/install.ps1).TrimStart([char]0xFEFF))) -Dir "$HOME\ascend-sleuth"

  参数也可用环境变量给：SLEUTH_INSTALL_DIR / SLEUTH_INSTALL_REPO / SLEUTH_INSTALL_REF。

  字符串里的变量一律写 ${Name}：PowerShell 的变量名可以含汉字，"$Dir跳过" 会被读成
  另一个变量名。括号不会，但一律写 ${Name} 就不依赖这个判断。
#>
param(
    [string]$Dir = $(if ($env:SLEUTH_INSTALL_DIR) { $env:SLEUTH_INSTALL_DIR } else { Join-Path $HOME 'ascend-sleuth' }),
    [string]$Repo = $(if ($env:SLEUTH_INSTALL_REPO) { $env:SLEUTH_INSTALL_REPO } else { 'https://github.com/pillumina/ascend-sleuth.git' }),
    [string]$Ref = $(if ($env:SLEUTH_INSTALL_REF) { $env:SLEUTH_INSTALL_REF } else { '' }),
    [switch]$NoUpdate,
    [switch]$NoDoctor,
    [switch]$NoPlugins
)

$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    [Console]::Error.WriteLine($Message)
    exit 2
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Fail '本机没有 git：clone 与后续更新都要它，先装 git 再重跑。'
}

# 下面跑的都是原生命令（git、python）。PowerShell 5.1 把它们的 stderr 当错误记录，
# $ErrorActionPreference = 'Stop' 会让命令在退出码之前就抛异常，clone 的进度输出也会被误判成失败。
# 失败一律按 $LASTEXITCODE 判，所以这里放开。
$ErrorActionPreference = 'Continue'

$installPy = Join-Path $Dir 'scripts/install.py'
if (Test-Path -LiteralPath $installPy) {
    Write-Host "已存在检出：${Dir}（跳过 clone，直接安装 / 更新）"
}
elseif (Test-Path -LiteralPath $Dir) {
    Fail "${Dir} 已存在但不是 ascend-sleuth 检出（缺 scripts/install.py），未改动。换一个目录（-Dir），或先把它移走。"
}
else {
    Write-Host "clone ${Repo} → ${Dir}"
    if ($Ref) { git clone --branch $Ref $Repo $Dir }
    else { git clone $Repo $Dir }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$pyExe = $null
$pyPre = @()
foreach ($cand in @(@('python3'), @('python'), @('py', '-3'))) {
    $exe = $cand[0]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $pre = @()
    if ($cand.Count -gt 1) { $pre = $cand[1..($cand.Count - 1)] }
    & $exe @pre -c 'import sys; raise SystemExit(0 if sys.version_info[0] >= 3 else 1)' | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $pyExe = $exe
        $pyPre = $pre
        break
    }
}

if (-not $pyExe) {
    Fail '本机没有可用的 Python 3（试过 python3、python、py -3）：先装 Python 3，再跑 python scripts\install.py。'
}

$rest = @()
if ($NoUpdate) { $rest += '--no-update' }
if ($NoDoctor) { $rest += '--no-doctor' }
if ($NoPlugins) { $rest += '--no-plugins' }

& $pyExe @pyPre $installPy @rest
exit $LASTEXITCODE
