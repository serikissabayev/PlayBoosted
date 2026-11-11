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
echo First run: creating environment, please wait 1-2 minutes...
%PY% -m venv "%VENV%"
if errorlevel 1 goto :err
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip >nul
"%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :err
:venvok
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0main.py" %*
exit /b 0
:err
echo.
echo [ERROR] Could not install dependencies. Check internet and try again.
pause
exit /b 1
