@echo off
rem Starts the app on Windows. The first run installs the Python packages.
rem Later runs update them, because YouTube changes often and old yt-dlp versions stop working.
setlocal
cd /d "%~dp0"
title YouTube to MP3
set "VENV=.venv\Scripts\python.exe"

if not exist "%VENV%" goto setup
"%VENV%" -m pip --version >nul 2>&1
if errorlevel 1 goto setup
echo Checking for updates.
"%VENV%" -m pip install --quiet --disable-pip-version-check --retries 0 --timeout 10 --upgrade -r requirements.txt
if errorlevel 1 echo Couldn't update the Python packages.
goto start

:setup
set "PYTHON="
call :try py -3
call :try python
call :try python3
if not defined PYTHON goto no_python
echo Setting up. This takes about a minute.
%PYTHON% -m venv --clear .venv
if errorlevel 1 goto stopped
"%VENV%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto no_packages

:start
"%VENV%" run.py %*
if errorlevel 1 goto stopped
exit /b 0

:try
if defined PYTHON exit /b 0
%* -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 exit /b 0
set "PYTHON=%*"
exit /b 0

:no_python
echo This app needs Python 3.11 or newer. Install it with this command:
echo.
echo   winget install --id Python.Python.3.13 -e
echo.
echo Then close this window and start the app again.
goto stopped

:no_packages
echo Couldn't install the Python packages. Check your internet connection, then start again.

:stopped
pause
exit /b 1
