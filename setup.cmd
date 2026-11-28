@echo off
rem Repair or update: reinstalls the packages and offers the desktop shortcut again.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
