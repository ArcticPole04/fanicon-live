@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [fix-live] Convert live HLS archives to mp4 via ffmpeg...
py -3 main.py fix-live --live-workers 2 %*
if errorlevel 1 python main.py fix-live --live-workers 2 %*
echo.
echo done. Check: py main.py status
pause



