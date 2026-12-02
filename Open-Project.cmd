@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-demo.ps1" %*
set "OPEN_PROJECT_EXIT=%ERRORLEVEL%"
if not "%OPEN_PROJECT_EXIT%"=="0" pause
exit /b %OPEN_PROJECT_EXIT%
