@echo off
rem IFL Gamehost launcher for Windows. Double-click to open Gamehost without a console window.
setlocal
cd /d "%~dp0"

set "PYW="
for %%P in (pythonw.exe) do if not "%%~$PATH:P"=="" set "PYW=%%~$PATH:P"
if not defined PYW (
  rem the "py" launcher from python.org installs: find the real interpreter through it
  for /f "delims=" %%I in ('py -3 -c "import sys,os; print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PYW=%%I"
)
if defined PYW if not exist "%PYW%" set "PYW="

if not defined PYW (
  echo Python 3 was not found.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
  echo or run:  winget install Python.Python.3.13
  echo.
  pause
  exit /b 1
)

"%PYW:pythonw.exe=python.exe%" -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo This Python has no Tkinter. Reinstall Python from python.org with "tcl/tk and IDLE" ticked.
  echo.
  pause
  exit /b 1
)

where node >nul 2>nul
if errorlevel 1 (
  echo Note: Node.js was not found. Gamecast needs Node.js 18 or newer: https://nodejs.org/
  echo       or run:  winget install OpenJS.NodeJS.LTS
  echo Gamehost will open anyway; you can set Node's location in Settings.
  timeout /t 6 >nul
)

start "" "%PYW%" "%~dp0gamehost.pyw" %*
