@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

set "LOG=%ROOT%\build_exe_log.txt"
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
"%PY%" -m pip install -r "%ROOT%\requirements.txt" -i https://pypi.org/simple >> "%LOG%" 2>&1
if errorlevel 1 (
  echo [WARN] pypi.org failed, retry default index...
  "%PY%" -m pip install -r "%ROOT%\requirements.txt" >> "%LOG%" 2>&1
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
if exist "%ROOT%\build" rmdir /s /q "%ROOT%\build"
if exist "%ROOT%\dist\FaniconArchive" rmdir /s /q "%ROOT%\dist\FaniconArchive"

echo.
echo [3/3] PyInstaller (onedir)... this may take several minutes
echo [3/3] PyInstaller start >> "%LOG%"
"%PY%" -m PyInstaller --noconfirm "%ROOT%\fanicon_archive.spec" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo [FAIL] PyInstaller failed. Open build_exe_log.txt for details.
  echo [FAIL] PyInstaller >> "%LOG%"
  echo.
  pause
  exit /b 1
)

if not exist "%ROOT%\dist\FaniconArchive\FaniconArchive.exe" (
  echo [FAIL] exe not found after build.
  echo [FAIL] missing exe >> "%LOG%"
  echo.
  pause
  exit /b 1
)

if not exist "%ROOT%\dist\FaniconArchive\config.example.yaml" (
  if exist "%ROOT%\config.example.yaml" copy /Y "%ROOT%\config.example.yaml" "%ROOT%\dist\FaniconArchive\" >nul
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
explorer "%ROOT%\dist\FaniconArchive"
pause
endlocal



