@echo off
setlocal
cd /d "%~dp0"
if exist "dist\PlayBoosted\PlayBoosted.exe" goto :built
echo PlayBoosted.exe not found, building...
call build_exe.bat
:built
if exist "dist\PlayBoosted\PlayBoosted.exe" goto :findiscc
echo Could not get PlayBoosted.exe
if not defined CI pause
exit /b 1
:findiscc
call :find
if defined ISCC goto :compile
echo Inno Setup not found, trying winget...
winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
call :find
if defined ISCC goto :compile
echo.
echo Inno Setup not found. Download it from https://jrsoftware.org/isdl.php
echo Install it and run this file again.
if not defined CI pause
exit /b 1
:compile
echo Building installer...
"%ISCC%" "installer\PlayBoosted.iss"
if errorlevel 1 goto :err
copy /y "installer\Output\PlayBoosted-Setup.exe" "%~dp0PlayBoosted-Setup.exe" >nul
echo.
echo ==============================================
echo  DONE: PlayBoosted-Setup.exe is next to this file
echo ==============================================
if not defined CI pause
exit /b 0
:err
echo.
echo [ERROR] Installer build failed. See messages above.
if not defined CI pause
exit /b 1
:find
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
exit /b 0
