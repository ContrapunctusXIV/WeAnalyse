@echo off
rem Keep this file ASCII-only: cmd.exe uses the system code page for BAT files.
setlocal
rem Double-click entry point; run.bat locates the project and Python.
call "%~dp0run.bat" ui %*
set "WEANALYSE_EXIT=%ERRORLEVEL%"
endlocal & exit /b %WEANALYSE_EXIT%
