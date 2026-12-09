@echo off
setlocal
title RE1 HD Trainer - save state
chcp 65001 >nul
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"

rem --- first run: build the Python environment automatically ---------------
if exist "%VPY%" goto :dependencies
echo.
echo  First run: setting up the Python environment...
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -m venv .venv
if errorlevel 1 goto :no_python

:dependencies
"%VPY%" -c "import frida" >nul 2>nul
if not errorlevel 1 goto :ready
echo.
echo  Installing dependencies (needs internet, first run only)...
"%VPY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :no_dependencies

:ready
if /i "%~1"=="setup" (
  echo.
  echo  Environment ready.
  exit /b 0
)
mode con: cols=72 lines=22
"%VPY%" -I trainer.py %*
rem Closes by itself when the game closes; stays open only if the trainer ended with an error.
if errorlevel 1 (
  echo.
  echo  The trainer ended with an error. See the message above and trainer.log.
  pause
)
exit /b 0

:no_python
echo.
echo  Python was not found. Install Python 3.11 or newer from
echo  https://www.python.org/downloads/ with "Add python.exe to PATH" checked,
echo  then open this file again.
pause
exit /b 1

:no_dependencies
echo.
echo  Could not install the dependencies. Check your internet connection and open this file again.
pause
exit /b 1
