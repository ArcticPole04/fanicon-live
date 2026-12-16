@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
echo [fix-live] Convert live HLS archives to mp4 via ffmpeg...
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
%PY% main.py fix-live --live-workers 2 %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo done. Check: py -3 main.py status
if not defined FANICON_NO_PAUSE pause
exit /b %RC%
