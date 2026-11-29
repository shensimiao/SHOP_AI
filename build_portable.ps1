# 生成便携版 zip（不依赖 Inno Setup，适合内测/免安装交付）
# 先运行 build_desktop.ps1 生成 dist\ShopPulse
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "dist\ShopPulse\ShopPulse.exe")) {
  throw "请先运行 build_desktop.ps1 生成 dist\ShopPulse"
}

$version = (Get-Content "update.json" -Raw | ConvertFrom-Json).version
# 替换为本机真实数据前先清空（保留授权公钥）
python make_clean_data.py --target "dist\ShopPulse\data"
Copy-Item "update.json" "dist\ShopPulse\update.json" -Force
$zip = "dist\店脉看板-$version-portable.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "dist\ShopPulse\*" -DestinationPath $zip -CompressionLevel Optimal
Write-Host "完成：$zip"
Write-Host "提醒：正式交付前请清空 data/ 里的本机订单、账号、授权与私钥，换成演示数据。"
