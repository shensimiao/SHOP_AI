@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

if "%~1"=="" goto menu

python -m pdd_workbench.cli %*
goto end

:menu
echo ============================================================
echo   拼多多工作台 自动化
echo ============================================================
echo   1  环境自检
echo   2  登录 1688
echo   3  登录 拼多多后台
echo   4  一键跑：对账 + 选品 + 铺货草稿
echo   5  只做售后对账
echo   6  只做选品
echo   7  只做铺货草稿
echo   8  同步拼多多售后单
echo   9  小额自动退款（干跑，不执行）
echo   0  启动客户端提权 worker（会弹 UAC）
echo ============================================================
set /p CH=请输入序号:

if "%CH%"=="1" python -m pdd_workbench.cli doctor
if "%CH%"=="2" python -m pdd_workbench.cli login 1688
if "%CH%"=="3" python -m pdd_workbench.cli login pdd
if "%CH%"=="4" python -m pdd_workbench.cli all
if "%CH%"=="5" python -m pdd_workbench.cli reconcile
if "%CH%"=="6" python -m pdd_workbench.cli select
if "%CH%"=="7" python -m pdd_workbench.cli distribute
if "%CH%"=="8" python -m pdd_workbench.cli sync aftersale --pages 5
if "%CH%"=="9" python -m pdd_workbench.cli refund
if "%CH%"=="0" python -m pdd_workbench.cli client elevate

:end
echo.
pause
