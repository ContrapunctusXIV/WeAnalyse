@echo off
chcp 65001 >nul
setlocal
rem WeAnalyse 2.0：双击打开可视化工作台；带参数时等价于 python -m weanalyse %*
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

rem 优先使用命令行中已有的 Python；不可用时尝试 Windows Python Launcher。
set "WEANALYSE_PYTHON="
python -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "WEANALYSE_PYTHON=python"
if not defined WEANALYSE_PYTHON (
  py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
  if not errorlevel 1 set "WEANALYSE_PYTHON=py -3"
)
if not defined WEANALYSE_PYTHON (
  echo [WeAnalyse] 未找到可用的 Python 3。
  echo 请先安装 Python 3.11 或更高版本，并勾选 Add Python to PATH。
  echo 下载地址：https://www.python.org/downloads/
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
  echo [WeAnalyse] 启动失败，退出码：%WEANALYSE_EXIT%
  echo 如果是依赖缺失，请先运行：python -m pip install -e .
  echo 需要排查环境时可运行：python -m weanalyse doctor
  pause
)
endlocal & exit /b %WEANALYSE_EXIT%
