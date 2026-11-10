@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PlayBoosted\venv-pyside"
echo === PlayBoosted: запуск с показом ошибок ===
where py
where python
echo.
if not exist "%VENV%\Scripts\python.exe" (
  echo Окружение ещё не создано, создаю...
  py -3 -m venv "%VENV%" 2>nul
  if not exist "%VENV%\Scripts\python.exe" python -m venv "%VENV%"
  "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
)
echo.
"%VENV%\Scripts\python.exe" --version
"%VENV%\Scripts\python.exe" -X utf8 main.py %* --dry-run
echo.
echo Код выхода: %errorlevel%
pause
