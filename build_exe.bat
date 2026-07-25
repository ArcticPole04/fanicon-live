@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

set "LOG=%~dp0build_exe_log.txt"
echo ============================================================ > "%LOG%"
echo   Fanicon Archive - Build GUI exe (PyInstaller) >> "%LOG%"
echo   %DATE% %TIME% >> "%LOG%"
echo ============================================================ >> "%LOG%"

echo ============================================================
echo   Fanicon Archive - Build GUI exe (PyInstaller)
echo   Log: build_exe_log.txt
echo ============================================================
echo.

set "PY="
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
  echo [FAIL] Python not found. Install Python 3.10+ and enable PATH.
  echo [FAIL] Python not found. >> "%LOG%"
  echo.
  pause
  exit /b 1
)
echo [OK] %PY%
echo [OK] %PY% >> "%LOG%"
"%PY%" --version
"%PY%" --version >> "%LOG%" 2>&1

echo.
echo [1/3] Install build deps...
echo [1/3] pip install >> "%LOG%"
"%PY%" -m pip install -U pip -q >> "%LOG%" 2>&1
"%PY%" -m pip install -r "%~dp0requirements.txt" -i https://pypi.org/simple >> "%LOG%" 2>&1
if errorlevel 1 (
  echo [WARN] pypi.org failed, retry default index...
  "%PY%" -m pip install -r "%~dp0requirements.txt" >> "%LOG%" 2>&1
)
"%PY%" -m pip install -U pyinstaller -i https://pypi.org/simple >> "%LOG%" 2>&1
if errorlevel 1 (
  "%PY%" -m pip install -U pyinstaller >> "%LOG%" 2>&1
)
"%PY%" -c "import PyInstaller,PySide6; print('PyInstaller', PyInstaller.__version__); print('PySide6 ok')" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo [FAIL] Missing PyInstaller or PySide6. See build_exe_log.txt
  echo [FAIL] import check >> "%LOG%"
  echo.
  pause
  exit /b 1
)
echo [OK] deps ready

echo.
echo [2/3] Clean previous build...
if exist "%~dp0build" rmdir /s /q "%~dp0build"
if exist "%~dp0dist\FaniconArchive" rmdir /s /q "%~dp0dist\FaniconArchive"

echo.
echo [3/3] PyInstaller (onedir)... this may take several minutes
echo [3/3] PyInstaller start >> "%LOG%"
"%PY%" -m PyInstaller --noconfirm "%~dp0fanicon_archive.spec" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo [FAIL] PyInstaller failed. Open build_exe_log.txt for details.
  echo [FAIL] PyInstaller >> "%LOG%"
  echo.
  pause
  exit /b 1
)

if not exist "%~dp0dist\FaniconArchive\FaniconArchive.exe" (
  echo [FAIL] exe not found after build.
  echo [FAIL] missing exe >> "%LOG%"
  echo.
  pause
  exit /b 1
)

if not exist "%~dp0dist\FaniconArchive\config.example.yaml" (
  if exist "%~dp0config.example.yaml" copy /Y "%~dp0config.example.yaml" "%~dp0dist\FaniconArchive\" >nul
)

echo.
echo ============================================================
echo   Build OK
echo   Run:  dist\FaniconArchive\FaniconArchive.exe
echo.
echo   First launch creates config.yaml beside the exe.
echo   ffmpeg is NOT bundled.
echo ============================================================
echo Build OK >> "%LOG%"
echo.
explorer "%~dp0dist\FaniconArchive"
pause
endlocal



