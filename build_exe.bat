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
  echo Python не найден. Установите его:  скачайте Python 3.12 или новее с python.org и отметьте Add python.exe to PATH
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
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onedir --contents-directory lib --name PlayBoosted --icon "%~dp0icon.ico" --add-data "gameboost\ui\fonts;gameboost\ui\fonts" ^
  --hidden-import win32pdh --hidden-import win32api --hidden-import pywintypes main.py || goto :err
copy /y "legal\*.txt" "dist\PlayBoosted\" >nul
copy /y "steam\installscript.vdf" "dist\PlayBoosted\" >nul
rmdir /s /q build 2>nul
echo.
echo ==============================================
echo  Готово: папка dist\PlayBoosted (PlayBoosted.exe и lib).
echo  Эту папку целиком заливают в Steam и из неё собирается установщик.
echo ==============================================
pause
exit /b 0
:err
echo.
echo Сборка не удалась. Проверьте интернет и попробуйте снова.
pause
exit /b 1
