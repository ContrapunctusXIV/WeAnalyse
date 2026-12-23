@echo off
setlocal
rem 双击入口：统一交给 run.bat 定位项目目录与 Python。
call "%~dp0run.bat" ui %*
set "WEANALYSE_EXIT=%ERRORLEVEL%"
endlocal & exit /b %WEANALYSE_EXIT%
