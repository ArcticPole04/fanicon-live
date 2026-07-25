@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [login] Fanicon session...
py -3 main.py login %*
if errorlevel 1 python main.py login %*
echo.
pause



