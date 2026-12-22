@echo off
rem Double-click to set up the Gamehost web panel in Docker.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker-setup.ps1"
set "RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %RESULT%
