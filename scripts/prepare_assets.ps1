$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

try {
    $Root = Split-Path -Parent $PSScriptRoot
    $FfmpegBin = Join-Path $Root "vendor\ffmpeg\bin"
    $Models = Join-Path $Root "models"
    New-Item -ItemType Directory -Force -Path $FfmpegBin, $Models | Out-Null

    $FfmpegExe = Join-Path $FfmpegBin "ffmpeg.exe"
    $FfprobeExe = Join-Path $FfmpegBin "ffprobe.exe"
    if (-not (Test-Path $FfmpegExe) -or -not (Test-Path $FfprobeExe)) {
        Write-Host "Downloading FFmpeg and FFprobe..."
        $Archive = Join-Path $Root "ffmpeg-windows.zip"
        $Extracted = Join-Path $Root "ffmpeg-windows"
        Invoke-WebRequest -Uri "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" -OutFile $Archive
        if (Test-Path $Extracted) {
            Remove-Item $Extracted -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $Extracted | Out-Null
        & tar.exe -xf $Archive -C $Extracted
        if ($LASTEXITCODE -ne 0) {
            throw "FFmpeg archive extraction failed with exit code $LASTEXITCODE."
        }
        Copy-Item (Get-ChildItem $Extracted -Recurse -Filter "ffmpeg.exe").FullName $FfmpegExe -Force
        Copy-Item (Get-ChildItem $Extracted -Recurse -Filter "ffprobe.exe").FullName $FfprobeExe -Force
        Remove-Item $Archive -Force
        Remove-Item $Extracted -Recurse -Force
    }

    $TinyModel = Join-Path $Models "tiny.pt"
    if (-not (Test-Path $TinyModel)) {
        Write-Host "Downloading Whisper tiny model..."
        Invoke-WebRequest -Uri "https://openaipublic.azureedge.net/main/whisper/models/65147644a518d12f04e32d6f3b26facc3f8dd46e5390956a9424a650c0ce22b9/tiny.pt" -OutFile $TinyModel
    }
    $ExpectedHash = "65147644a518d12f04e32d6f3b26facc3f8dd46e5390956a9424a650c0ce22b9"
    $Sha256 = [System.Security.Cryptography.SHA256]::Create()
    $Stream = [System.IO.File]::OpenRead($TinyModel)
    try {
        $HashBytes = $Sha256.ComputeHash($Stream)
    }
    finally {
        $Stream.Dispose()
        $Sha256.Dispose()
    }
    $ActualHash = [System.BitConverter]::ToString($HashBytes).Replace("-", "").ToLowerInvariant()
    if ($ActualHash -ne $ExpectedHash) {
        Remove-Item $TinyModel -Force
        throw "Whisper tiny model hash mismatch."
    }
    Write-Host "Build assets are ready."
}
catch {
    $Message = $_.Exception.Message -replace "[\r\n]+", " "
    $Message = $Message.Replace("%", "%25")
    Write-Output "::error title=VoxCue asset preparation failed::$Message"
    exit 1
}
