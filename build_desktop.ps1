# 构建店脉桌面客户端（PyInstaller）
# 注意：部分公司电脑启用了 Application Control，会拦截新生成的未签名 exe；
# 这类机器请直接用 pythonw + desktop.py（见 店脉看板.lnk）。
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -m PyInstaller --noconfirm --clean --windowed --name "ShopPulse" `
  --icon "assets\app.ico" `
  --hidden-import webview.platforms.edgechromium `
  --hidden-import webview.platforms.winforms `
  --hidden-import clr desktop.py

Copy-Item "index.html" "dist\ShopPulse\" -Force
Copy-Item "assets" "dist\ShopPulse\assets" -Recurse -Force
Copy-Item "data" "dist\ShopPulse\data" -Recurse -Force
Copy-Item "update.json" "dist\ShopPulse\update.json" -Force
# 发行私钥和本机授权状态绝不能随安装包发布
foreach ($f in @("license_private.pem", "license.json")) {
  $p = Join-Path "dist\ShopPulse\data" $f
  if (Test-Path $p) { Remove-Item $p -Force }
}
Write-Host "完成：dist\ShopPulse\ShopPulse.exe（已移除签发私钥与本机授权）"
Write-Host "注意：data/ 里还有本机订单/账号/商品数据，正式交付前请换成干净的演示数据。"
