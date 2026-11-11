@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PlayBoosted\venv-pyside"
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY ( python --version >nul 2>nul && set "PY=python" )
if not defined PY ( python3 --version >nul 2>nul && set "PY=python3" )
if not defined PY ( if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe" )
if not defined PY (
  echo Python не найден. Установите его командой:  скачайте Python 3.12 или новее с python.org и отметьте Add python.exe to PATH
  echo После установки запустите этот файл снова.
  pause
  exit /b 1
)
if not exist "%VENV%\Scripts\python.exe" (
  echo Первый запуск: создаю окружение и ставлю зависимости, подождите 1-2 минуты...
  %PY% -m venv "%VENV%" || goto :err
  "%VENV%\Scripts\python.exe" -m pip install --upgrade pip >nul
  "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt || goto :err
)
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0main.py" %*
exit /b 0
:err
echo.
echo Не удалось установить зависимости. Проверьте интернет и попробуйте снова.
pause
exit /b 1
