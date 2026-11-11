@echo off
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PlayBoosted\venv-pyside"
set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :havepy
python --version >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto :havepy
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set PY="%%D\python.exe"
if defined PY goto :havepy
echo.
echo [ERROR] Python not found.
echo Install Python 3.12 or newer from https://www.python.org/downloads/windows/
echo and tick "Add python.exe to PATH". Then open a NEW window and run this file again.
pause
exit /b 1
:havepy
echo Using Python: %PY%
if exist "%VENV%\Scripts\python.exe" goto :venvok
%PY% -m venv "%VENV%"
"%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
:venvok
echo.
"%VENV%\Scripts\python.exe" --version
"%VENV%\Scripts\python.exe" -X utf8 main.py %* --dry-run
echo.
echo Exit code: %errorlevel%
pause
