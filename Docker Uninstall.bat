@echo off
rem Double-click to remove the Docker version of Gamehost. It asks before it deletes anything.
rem One line, from another folder: the script can delete this file and its folder.
cd /d "%TEMP%" & powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker-uninstall.ps1" & pause & exit
