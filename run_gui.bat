@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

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
  echo Python not found. Run install.bat first.
  pause
  exit /b 1
)

"%PY%" -c "import PySide6" 2>nul
if errorlevel 1 (
  echo Installing PySide6...
  "%PY%" -m pip install -r "%~dp0requirements.txt"
)

"%PY%" "%~dp0gui_main.py"
if errorlevel 1 pause
endlocal



