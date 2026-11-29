param(
    [string]$Workspace = "$HOME\Documents\deepseek-harness\default-workspace",
    [int]$Port = 9600
)

$ErrorActionPreference = "Stop"
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if (-not (Test-Path $edge)) { $edge = "C:\Program Files\Microsoft\Edge\Application\msedge.exe" }
if (-not (Test-Path $edge)) { throw "未找到 msedge.exe" }

$ext = Join-Path $Workspace "pdd_workbench\vendor\ext\1688caigou"
if (-not (Test-Path $ext)) { throw "缺少扩展目录: $ext" }

$profile = Join-Path $Workspace "pdd_workbench\profiles\edge"
New-Item -ItemType Directory -Path $profile -Force | Out-Null

$args = @(
    "--remote-debugging-port=$Port",
    "--remote-allow-origins=*",
    "--user-data-dir=$profile",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-features=msEdgeSidebarV2",
    "--window-size=1600,1000",
    "--load-extension=$ext",
    "https://air.1688.com/kapp/1688-pc-front/procurement-center/businessOpportunity/downstreamList"
)

Write-Host "启动 Edge，调试端口 $Port"
Write-Host "扩展: $ext"
Start-Process -FilePath $edge -ArgumentList $args
