@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   Fanicon Archive - Environment Check / Install
echo   Personal backup tool for YOUR joined communities only
echo ============================================================
echo.

set "ERR=0"
set "PY="
set "FFMPEG_FOUND="

:: ---------- Python ----------
echo [1/5] Checking Python...
where py >nul 2>&1
if not errorlevel 1 (
  for /f "tokens=*" %%i in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PY=%%i"
)
if not defined PY (
  where python >nul 2>&1
  if not errorlevel 1 (
    for /f "tokens=*" %%i in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PY=%%i"
  )
)
if not defined PY (
  echo   [FAIL] Python 3 not found.
  echo   Install from https://www.python.org/downloads/
  echo   Setup: enable "Add python.exe to PATH"
  set "ERR=1"
  goto :ffmpeg
)
echo   [OK] %PY%
"%PY%" -c "import sys; exit(0 if sys.version_info>=(3,10) else 1)" 2>nul
if errorlevel 1 (
  echo   [WARN] Python 3.10+ recommended. Current:
  "%PY%" --version
) else (
  "%PY%" --version
)

:: ---------- pip / requirements ----------
echo.
echo [2/5] Installing Python packages (requirements.txt)...
"%PY%" -m pip install --upgrade pip -q
if errorlevel 1 (
  echo   [WARN] pip upgrade failed, continue...
)
"%PY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo   [FAIL] pip install failed. Check network / mirror.
  set "ERR=1"
) else (
  echo   [OK] requirements installed
  "%PY%" -c "import requests; print('  requests', requests.__version__)"
)

:: ---------- config ----------
echo.
echo [3/5] Config file...
if exist "%~dp0config.yaml" (
  echo   [OK] config.yaml already exists (kept)
) else (
  if exist "%~dp0config.example.yaml" (
    copy /Y "%~dp0config.example.yaml" "%~dp0config.yaml" >nul
    echo   [OK] created config.yaml from example
    echo   [!]  Edit config.yaml: fanicon_id/password OR cookies_path
  ) else (
    echo   [FAIL] config.example.yaml missing
    set "ERR=1"
  )
)

:: ---------- ffmpeg ----------
:ffmpeg
echo.
echo [4/5] Checking ffmpeg (needed for live archive -^> mp4)...

where ffmpeg >nul 2>&1
if not errorlevel 1 (
  for /f "tokens=*" %%i in ('where ffmpeg') do (
    set "FFMPEG_FOUND=%%i"
    goto :ffmpeg_ok
  )
)

for %%P in (
  "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe"
  "%ProgramFiles%\ffmpeg\bin\ffmpeg.exe"
  "%ProgramFiles(x86)%\ffmpeg\bin\ffmpeg.exe"
  "C:\ffmpeg\bin\ffmpeg.exe"
  "C:\驱动\ffmpeg-master-latest-win64-gpl-shared\bin\ffmpeg.exe"
  "C:\tools\ffmpeg\bin\ffmpeg.exe"
) do (
  if exist %%~P (
    set "FFMPEG_FOUND=%%~P"
    goto :ffmpeg_ok
  )
)

echo   [MISS] ffmpeg not found in PATH / common folders.
where winget >nul 2>&1
if not errorlevel 1 (
  echo   Trying winget install Gyan.FFmpeg ...
  winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
  where ffmpeg >nul 2>&1
  if not errorlevel 1 (
    for /f "tokens=*" %%i in ('where ffmpeg') do (
      set "FFMPEG_FOUND=%%i"
      goto :ffmpeg_ok
    )
  )
  echo   [WARN] winget done but ffmpeg still not on PATH.
  echo   Re-open terminal, or set ffmpeg_path in config.yaml
) else (
  echo   [WARN] winget not available.
  echo   Download: https://www.gyan.dev/ffmpeg/builds/
  echo   Then set ffmpeg_path in config.yaml
)
goto :dirs

:ffmpeg_ok
echo   [OK] %FFMPEG_FOUND%
"%FFMPEG_FOUND%" -version 2>nul | findstr /i "version"
if defined PY if exist "%~dp0config.yaml" (
  "%PY%" "%~dp0tools\write_ffmpeg_path.py" "%FFMPEG_FOUND%"
)

:dirs
echo.
echo [5/5] Data folders...
if not exist "%~dp0media" mkdir "%~dp0media"
echo   [OK] media\
echo   sqlite.db / session.json created on first run

echo.
echo ============================================================
if "%ERR%"=="1" (
  echo   Install finished with ERRORS. Fix items marked [FAIL].
) else (
  echo   Install OK.
)
echo.
echo   Next steps:
echo     GUI:  run_gui.bat     (or build_exe.bat -^> dist\FaniconArchive)
echo     CLI:
echo       1. Edit config.yaml  (account or cookies.txt)
echo       2. login.bat
echo       3. sync.bat          (incremental; first run pulls history)
echo       4. fix-live.bat      (optional: live HLS to mp4)
echo.
echo   Do NOT upload: config.yaml session.json cookies media sqlite.db
echo ============================================================
echo.
pause
endlocal



