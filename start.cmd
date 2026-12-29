@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONPATH="
set "PYTHONHOME="
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
title DeliveryTimeLab
set "DEMO=.local\demo-3.13.7"
set "VENV=.local\venv-demo"
if exist "runtime\python.exe" goto :offline
if exist "%VENV%\Scripts\python.exe" goto :packages
if exist "%DEMO%\python.exe" if exist "%DEMO%\python313._pth" goto :prepare
if /i "%DELIVERY_PORTABLE%"=="1" goto :portable
py -3.13 -I -c "import struct,sys;sys.exit(struct.calcsize('P')!=8)" >nul 2>nul
if errorlevel 1 goto :portable
echo Preparing an isolated Python 3.13 environment in .local ...
py -3.13 -I -m venv "%VENV%"
if errorlevel 1 goto :failed
:packages
"%VENV%\Scripts\python.exe" -I -B "tools\check_demo.py"
if not errorlevel 1 goto :venv
echo Installing demo dependencies using pip. The first run may need Internet access.
"%VENV%\Scripts\python.exe" -I -m pip --disable-pip-version-check install --only-binary=:all: -r requirements-demo.txt
if errorlevel 1 goto :failed
"%VENV%\Scripts\python.exe" -I -B "tools\check_demo.py"
if errorlevel 1 goto :failed
:venv
set "APP_PY=%VENV%\Scripts\python.exe"
goto :serve
:offline
set "APP_PY=runtime\python.exe"
goto :serve
:portable
echo Preparing the verified Python 3.13.7 x64 runtime from python.org ...
echo Only this project's .local directory is used. See docs/guide.md for manual setup.
if not exist ".local" mkdir ".local"
if not exist ".local" goto :failed
if exist ".local\python-3.13.7.zip" (
    powershell.exe -NoProfile -NonInteractive -Command "$env:PSModulePath=$PSHOME+'\Modules;'+$env:PSModulePath; if ((Get-FileHash -LiteralPath '.local\python-3.13.7.zip' -Algorithm SHA256).Hash -eq 'f6cca216a359be84797cabb54149ce5e062afb16cc7567eb7fc51cacb2d86b65') {exit 0} else {exit 1}"
    if not errorlevel 1 goto :extract
)
curl.exe --fail --location --progress-bar --proto "=https" --proto-redir "=https" --retry 2 --connect-timeout 20 --speed-limit 1024 --speed-time 25 --max-time 180 "https://www.python.org/ftp/python/3.13.7/python-3.13.7-embed-amd64.zip" --output ".local\python-3.13.7.zip"
if errorlevel 1 goto :failed
:extract
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $env:PSModulePath=$PSHOME+'\Modules;'+$env:PSModulePath; $p='.local\python-3.13.7.zip'; if ((Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -ne 'f6cca216a359be84797cabb54149ce5e062afb16cc7567eb7fc51cacb2d86b65') {throw 'Python SHA-256 mismatch'}; Expand-Archive -LiteralPath $p -DestinationPath $env:DEMO -Force"
if errorlevel 1 goto :failed
:prepare
"%DEMO%\python.exe" -X utf8 -B "tools\windows_demo.py"
if errorlevel 1 goto :failed
set "APP_PY=%DEMO%\python.exe"
:serve
"%APP_PY%" -X utf8 -B -m delivery.web %*
if errorlevel 1 goto :failed
popd
exit /b 0
:failed
echo Startup failed. Check the error above and the troubleshooting section of docs/guide.md.
popd
if not defined DELIVERY_NO_PAUSE pause
exit /b 1
