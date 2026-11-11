@echo off
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PlayBoosted\venv-pyside"
if exist "%VENV%\Scripts\python.exe" goto :ok
echo Run run.bat once first, it installs dependencies.
pause
exit /b 1
:ok
"%VENV%\Scripts\python.exe" -X utf8 main.py --selftest --dry-run > "%~dp0selftest.txt" 2>&1
type "%~dp0selftest.txt"
echo.
echo Result saved to selftest.txt
pause
