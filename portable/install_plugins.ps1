param(
    [string]$Workspace = "$HOME\Documents\deepseek-harness\default-workspace",
    [string]$Profile = "$HOME\.dsh\profiles\desktop",
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$src = Join-Path $root "workspace"

Write-Host "== 店脉插件移植 ==" -ForegroundColor Cyan
Write-Host "工作区: $Workspace"
Write-Host "Profile: $Profile"

if (-not (Test-Path $src)) { throw "缺少 workspace 目录" }
New-Item -ItemType Directory -Path $Workspace -Force | Out-Null

$dirs = @("pdd-plugin", "pdd-cs-plugin", "pdd-login-plugin", "pdd-publish-plugin", "wechat-plugin", "pdd_workbench")
foreach ($d in $dirs) {
    Write-Host "复制 $d ..."
    robocopy (Join-Path $src $d) (Join-Path $Workspace $d) /E /NFL /NDL /NJH /NJS /NP | Out-Null
}

python (Join-Path $root "register_plugins.py") --workspace $Workspace --profile $Profile

# 初始化运行目录（数据/登录态为空，首次使用时生成）
$wb = Join-Path $Workspace "pdd_workbench"
foreach ($sub in @("data", "data\cookies", "data\import", "profiles", "logs", "output")) {
    New-Item -ItemType Directory -Path (Join-Path $wb $sub) -Force | Out-Null
}

if (-not $SkipPip) {
    $req = Join-Path $root "requirements.txt"
    if (Test-Path $req) {
        Write-Host "安装 Python 依赖 ..."
        python -m pip install -r $req
    }
}

Write-Host ''
Write-Host '完成。下一步：'
Write-Host '1. 重启 DSH（关闭后重新打开桌面端 / dsh web）'
Write-Host '2. 运行 start_edge.ps1 启动带 1688 扩展的 Edge'
Write-Host '3. 在 Edge 中登录 1688；对 DSH 说发码 登录拼多多'
Write-Host '4. 打开 edge://extensions 确认 1688官方采购助手 已启用（开发者模式）'
