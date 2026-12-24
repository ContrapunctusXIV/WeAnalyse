@echo off
rem Keep this file ASCII-only: cmd.exe uses the system code page for BAT files.
chcp 65001 >nul
setlocal
rem Open the UI without arguments; otherwise forward arguments to the CLI.
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

rem Prefer Python on PATH, then try the Windows Python Launcher.
set "WEANALYSE_PYTHON="
python -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "WEANALYSE_PYTHON=python"
if not defined WEANALYSE_PYTHON (
  py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
  if not errorlevel 1 set "WEANALYSE_PYTHON=py -3"
)
if not defined WEANALYSE_PYTHON (
  echo [WeAnalyse] Python 3 was not found.
  echo Install Python 3.11 or newer and enable Add Python to PATH.
  echo Download: https://www.python.org/downloads/
  pause
  exit /b 1
)

if "%~1"=="" (
  %WEANALYSE_PYTHON% -m weanalyse ui
) else (
  %WEANALYSE_PYTHON% -m weanalyse %*
)
set "WEANALYSE_EXIT=%ERRORLEVEL%"
if not "%WEANALYSE_EXIT%"=="0" (
  echo.
  echo [WeAnalyse] Startup failed with exit code %WEANALYSE_EXIT%
  echo If dependencies are missing, run: python -m pip install -e .
  echo For environment diagnostics, run: python -m weanalyse doctor
  pause
)
endlocal & exit /b %WEANALYSE_EXIT%
