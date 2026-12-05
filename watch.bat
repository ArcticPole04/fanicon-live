@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [watch] 常驻守望：直播一开就通知 + 录制
echo [watch] Ctrl+C 停止。只通知不录： watch.bat --no-record
echo.
py -3 main.py watch %*
if errorlevel 1 python main.py watch %*
echo.
pause
