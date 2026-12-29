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
if not defined CI pause
exit /b 1
:havepy
echo Using Python: %PY%
if exist "%VENV%\Scripts\python.exe" goto :venvok
echo Creating environment and installing dependencies, please wait...
%PY% -m venv "%VENV%"
if errorlevel 1 goto :err
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip >nul
"%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :err
:venvok
echo Building PlayBoosted.exe, this takes 1-3 minutes...
"%VENV%\Scripts\python.exe" -m pip install pyinstaller
if errorlevel 1 goto :err
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onedir --contents-directory lib --name PlayBoosted --icon "%~dp0icon.ico" --add-data "gameboost\ui\fonts;gameboost\ui\fonts" --add-data "gameboost\ui\app_icon.png;gameboost\ui" --add-data "gameboost\ui\assets;gameboost\ui\assets" --hidden-import win32pdh --hidden-import win32api --hidden-import pywintypes main.py
if errorlevel 1 goto :err
copy /y "legal\*.txt" "dist\PlayBoosted\" >nul
xcopy /y /i /q "legal\licenses" "dist\PlayBoosted\licenses" >nul
if errorlevel 1 goto :err
copy /y "steam\installscript.vdf" "dist\PlayBoosted\" >nul
if exist "tools\PresentMon*.exe" goto :havepm
echo Downloading PresentMon for the FPS overlay...
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\get_presentmon.ps1"
if errorlevel 1 goto :err
:havepm
copy /y "tools\PresentMon*.exe" "dist\PlayBoosted\" >nul 2>nul
if not exist "dist\PlayBoosted\PresentMon*.exe" echo NOTE: tools\PresentMon.exe not found, FPS overlay will show a dash. See tools\README.txt
rmdir /s /q build 2>nul
echo.
echo ==============================================
echo  DONE: folder dist\PlayBoosted (PlayBoosted.exe and lib)
echo ==============================================
if not defined CI pause
exit /b 0
:err
echo.
echo [ERROR] Build failed. Read the messages above (check internet, Python version).
if not defined CI pause
exit /b 1
