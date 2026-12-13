@echo off
setlocal
cd /d "%~dp0"

if defined CI goto ci
call :build
set "build_exit=%errorlevel%"
pause
exit /b %build_exit%

:ci
call :build > "build-windows.log" 2>&1
set "build_exit=%errorlevel%"
type "build-windows.log"
if not defined GITHUB_STEP_SUMMARY exit /b %build_exit%
echo ### VoxCue build log > "%GITHUB_STEP_SUMMARY%"
echo ```text >> "%GITHUB_STEP_SUMMARY%"
type "build-windows.log" >> "%GITHUB_STEP_SUMMARY%"
echo ``` >> "%GITHUB_STEP_SUMMARY%"
if "%build_exit%"=="0" exit /b 0
powershell -NoProfile -Command "$text = [IO.File]::ReadAllText('build-windows.log'); $text = [regex]::Replace($text,'[\r\n]+',' | '); $text = [regex]::Replace($text,'[^\x20-\x7E]','?'); if ($text.Length -gt 12000) { $text = $text.Substring($text.Length - 12000) }; $text = $text.Replace('%','%25'); Write-Output ('::error title=VoxCue build failed::' + $text)"
exit /b %build_exit%

:build
where python >nul 2>nul
if errorlevel 1 goto python_missing
if exist ".venv\Scripts\python.exe" goto prepare
python -m venv .venv
if errorlevel 1 goto error

:prepare
echo [1/3] Preparing FFmpeg and Whisper model...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\prepare_assets.ps1"
if errorlevel 1 goto error
echo [2/3] Installing Python dependencies...
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller==6.19.0
if errorlevel 1 goto error
echo [3/3] Building VoxCue with PyInstaller...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --name "VoxCue" --collect-all stable_whisper --collect-all whisper --add-binary "vendor\ffmpeg\bin\ffmpeg.exe;ffmpeg/bin" --add-binary "vendor\ffmpeg\bin\ffprobe.exe;ffmpeg/bin" --add-data "models\tiny.pt;models" app.py
if errorlevel 1 goto error
echo.
echo Build ready: dist\VoxCue\VoxCue.exe
exit /b 0

:python_missing
echo Python 3.11 or newer, 64-bit, is required. Add python.exe to PATH.
goto error

:error
echo.
echo Build failed. See the messages above.
exit /b 1
