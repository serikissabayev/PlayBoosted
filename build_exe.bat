@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\GameBoost\venv"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo Python не найден. Установите его:  winget install Python.Python.3.12
  pause
  exit /b 1
)
if not exist "%VENV%\Scripts\python.exe" (
  echo Создаю окружение и ставлю зависимости...
  %PY% -m venv "%VENV%" || goto :err
  "%VENV%\Scripts\python.exe" -m pip install --upgrade pip >nul
  "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt || goto :err
)
echo Собираю PlayBoosted.exe, это займёт 1-3 минуты...
"%VENV%\Scripts\python.exe" -m pip install pyinstaller || goto :err
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onefile --name PlayBoosted --icon "%~dp0icon.ico" --add-data "gameboost\ui\fonts;gameboost\ui\fonts" ^
  --hidden-import win32pdh --hidden-import win32api --hidden-import pywintypes main.py || goto :err
copy /y "dist\PlayBoosted.exe" "%~dp0PlayBoosted.exe" >nul
rmdir /s /q build 2>nul
echo.
echo ==============================================
echo  Готово: PlayBoosted.exe лежит рядом с этим файлом.
echo  Python и папка проекта больше не нужны.
echo ==============================================
pause
exit /b 0
:err
echo.
echo Сборка не удалась. Проверьте интернет и попробуйте снова.
pause
exit /b 1
