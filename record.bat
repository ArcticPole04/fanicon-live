@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [record] 录制当前正在直播的流
echo [record] 指定卡片： record.bat --card-id 12345 --fanclub-id 678
echo.
py -3 main.py record --on-air %*
if errorlevel 1 python main.py record --on-air %*
echo.
pause
