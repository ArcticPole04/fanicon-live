@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [sync] Incremental by default. Full rescan: sync.bat --full
py -3 main.py sync %*
if errorlevel 1 python main.py sync %*
echo.
echo done. Check: py main.py status
pause



