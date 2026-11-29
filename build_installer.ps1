# 构建 Windows 安装包（需要先安装 Inno Setup 6）
# 1) 先运行 build_desktop.ps1 生成 dist\ShopPulse
# 2) 再运行本脚本
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "dist\ShopPulse\ShopPulse.exe")) {
  throw "请先运行 build_desktop.ps1 生成 dist\ShopPulse"
}

$candidates = @(
  "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
)
$iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
  throw "未找到 ISCC.exe，请先安装 Inno Setup 6：https://jrsoftware.org/isinfo.php"
}

& $iscc "installer.iss"
Write-Host "完成：dist\店脉看板-1.1.0-setup.exe"
