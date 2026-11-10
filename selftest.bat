@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PlayBoosted\venv-pyside"
if not exist "%VENV%\Scripts\python.exe" (
  echo Сначала запустите run.bat один раз, он поставит зависимости.
  pause
  exit /b 1
)
"%VENV%\Scripts\python.exe" -X utf8 main.py --selftest --dry-run > "%~dp0selftest.txt" 2>&1
type "%~dp0selftest.txt"
echo.
echo Результат сохранён в selftest.txt
pause
