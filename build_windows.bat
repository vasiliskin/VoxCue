@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto python_missing
if exist ".venv\Scripts\python.exe" goto prepare
python -m venv .venv
if errorlevel 1 goto error

:prepare
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\prepare_assets.ps1"
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller==6.19.0
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --name "VoxCue" --collect-all stable_whisper --collect-all whisper --add-binary "vendor\ffmpeg\bin\ffmpeg.exe;ffmpeg/bin" --add-binary "vendor\ffmpeg\bin\ffprobe.exe;ffmpeg/bin" --add-data "models\tiny.pt;models" app.py
if errorlevel 1 goto error
echo.
echo Build ready: dist\VoxCue\VoxCue.exe
pause
exit /b 0

:python_missing
echo Python 3.11 or newer, 64-bit, is required. Add python.exe to PATH.
goto error

:error
echo.
echo Build failed. See the messages above.
pause
exit /b 1
