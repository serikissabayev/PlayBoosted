@echo off
chcp 65001 >nul
title Установка Python для PlayBoosted
echo Скачиваю Python 3.12 с python.org (около 25 МБ)...
set "PYURL=https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
set "PYEXE=%TEMP%\python-3.12.8-amd64.exe"
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing '%PYURL%' -OutFile '%PYEXE%'"
if not exist "%PYEXE%" goto :err
echo Ставлю в ваш профиль (права администратора не нужны)...
"%PYEXE%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=0 Include_test=0 Shortcuts=0
if errorlevel 1 goto :err
del "%PYEXE%" >nul 2>nul
echo.
echo Готово. Закройте это окно и запустите build_exe.bat заново.
pause
exit /b 0
:err
echo.
echo Не получилось скачать или поставить Python автоматически.
echo Скачайте вручную: https://www.python.org/downloads/windows/
echo Установщик Windows installer (64-bit), галочка "Add python.exe to PATH".
pause
exit /b 1
