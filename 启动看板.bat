@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 店脉 ShopPulse - 本地看板

where python >nul 2>nul
if errorlevel 1 goto NOPYTHON

python "%~dp0serve.py"
goto END

:NOPYTHON
echo 未检测到 Python，直接用浏览器打开本地文件。
echo 提示：安装 Python 后双击本文件可获得更稳定的访问地址。
start "" "index.html"

:END
