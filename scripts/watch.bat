@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
echo [watch] 常驻守望：直播一开就通知 + 录制
echo [watch] Ctrl+C 停止。只通知不录： scripts\watch.bat --no-record
echo.
set "PY="
where py >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  where python >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo [FAIL] Python not found. Install Python 3.10+ and enable PATH.
  if not defined FANICON_NO_PAUSE pause
  exit /b 1
)
%PY% main.py watch %*
set "RC=%ERRORLEVEL%"
echo.
if not defined FANICON_NO_PAUSE pause
exit /b %RC%
