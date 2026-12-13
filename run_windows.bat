@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto python_missing
if exist ".venv\Scripts\python.exe" goto install
python -m venv .venv
if errorlevel 1 goto error

:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto error
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\prepare_assets.ps1"
if errorlevel 1 goto error
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto error
exit /b 0

:python_missing
echo Python 3.11 or newer, 64-bit, is required. Add python.exe to PATH.
goto error

:error
echo.
echo Launch failed. See the messages above.
pause
exit /b 1
