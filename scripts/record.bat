@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
echo [record] 录制当前正在直播的流
echo [record] 指定卡片： scripts\record.bat --card-id 12345 --fanclub-id 678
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
if "%~1"=="" (
  %PY% main.py record --on-air
) else (
  %PY% main.py record %*
)
set "RC=%ERRORLEVEL%"
echo.
if not defined FANICON_NO_PAUSE pause
exit /b %RC%
