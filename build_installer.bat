@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem 1. Нужна готовая папка dist\PlayBoosted, при необходимости соберём
if not exist "dist\PlayBoosted\PlayBoosted.exe" (
  echo PlayBoosted.exe не найден, собираю...
  call build_exe.bat
)
if not exist "dist\PlayBoosted\PlayBoosted.exe" (
  echo Не удалось получить PlayBoosted.exe
  pause
  exit /b 1
)

rem 2. Ищем компилятор Inno Setup
call :find
if not defined ISCC (
  echo Inno Setup не найден, ставлю через winget...
  winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
  call :find
)
if not defined ISCC (
  echo.
  echo Не удалось найти Inno Setup. Скачайте его вручную: https://jrsoftware.org/isdl.php
  echo Установите и запустите этот файл снова.
  pause
  exit /b 1
)

rem 3. Собираем установщик
echo Собираю установщик...
"%ISCC%" "installer\PlayBoosted.iss" || goto :err
copy /y "installer\Output\PlayBoosted-Setup.exe" "%~dp0PlayBoosted-Setup.exe" >nul
echo.
echo ==============================================
echo  Готово: PlayBoosted-Setup.exe лежит рядом с этим файлом.
echo ==============================================
pause
exit /b 0

:err
echo.
echo Сборка установщика не удалась. Пришлите текст ошибки выше.
pause
exit /b 1

:find
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
exit /b 0
