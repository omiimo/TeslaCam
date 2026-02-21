# =============================================================================
# Tesla Dashcam Composer – Windows Dependency Installer
# =============================================================================
# Installs ffmpeg via winget (Gyan full build – includes drawtext, NVENC).
#
# Usage:  Right-click -> Run with PowerShell
#    or:  powershell -ExecutionPolicy Bypass -File setup_windows.ps1
#    or:  powershell -ExecutionPolicy Bypass -File setup_windows.ps1 -Auto
# =============================================================================

param(
    [switch]$Auto
)

$ErrorActionPreference = "Stop"

function Write-Info  { param($Msg) Write-Host "[INFO]  $Msg" -ForegroundColor Green }
function Write-Warn  { param($Msg) Write-Host "[WARN]  $Msg" -ForegroundColor Yellow }
function Write-Err   { param($Msg) Write-Host "[ERROR] $Msg" -ForegroundColor Red }

function Confirm-Step {
    param($Prompt)
    if ($Auto) { return $true }
    $answer = Read-Host "$Prompt [Y/n]"
    return ($answer -ne 'n' -and $answer -ne 'N')
}

# ---------------------------------------------------------------------------
# 1. Check platform
# ---------------------------------------------------------------------------
if ($env:OS -ne "Windows_NT") {
    Write-Err "This script is for Windows only. Use setup_mac.sh on macOS."
    exit 1
}

Write-Info "Windows detected  ($([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture))"

# ---------------------------------------------------------------------------
# 2. Python 3
# ---------------------------------------------------------------------------
$pythonCmd = $null
foreach ($cmd in @("python", "python3", "py")) {
    try {
        $ver = & $cmd --version 2>&1
        if ($ver -match "Python 3\.") {
            $pythonCmd = $cmd
            break
        }
    } catch { }
}

if ($pythonCmd) {
    $pyVer = & $pythonCmd --version 2>&1
    Write-Info "Python ................. OK  ($pyVer)"
} else {
    Write-Warn "Python 3 not found."
    if (Confirm-Step "Install Python 3 via winget?") {
        Write-Info "Installing Python 3..."
        winget install Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        # Refresh PATH
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                     [System.Environment]::GetEnvironmentVariable("Path", "User")
        Write-Info "Python 3 installed. You may need to restart your terminal."
    } else {
        Write-Err "Python 3.7+ is required. Aborting."
        exit 1
    }
}

# ---------------------------------------------------------------------------
# 3. winget availability
# ---------------------------------------------------------------------------
$hasWinget = $false
try {
    $null = Get-Command winget -ErrorAction Stop
    $hasWinget = $true
    Write-Info "winget ................. OK"
} catch {
    Write-Warn "winget not found. winget ships with Windows 10 1809+ / Windows 11."
    Write-Warn "Please install App Installer from the Microsoft Store first."
}

# ---------------------------------------------------------------------------
# 4. FFmpeg
# ---------------------------------------------------------------------------
function Test-FFmpeg {
    param($Path)
    try {
        $filters = & $Path -hide_banner -filters 2>&1 | Out-String
        $encoders = & $Path -hide_banner -encoders 2>&1 | Out-String
        $hasDraw = $filters -match "drawtext"
        $hasNvenc = $encoders -match "hevc_nvenc"
        return @{ OK = $hasDraw; HasNvenc = $hasNvenc; HasDraw = $hasDraw }
    } catch {
        return @{ OK = $false; HasNvenc = $false; HasDraw = $false }
    }
}

$ffmpegPath = $null
$candidates = @(
    (Get-Command ffmpeg -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "C:\ffmpeg\bin\ffmpeg.exe",
    "C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    "$env:USERPROFILE\scoop\apps\ffmpeg\current\bin\ffmpeg.exe",
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links\ffmpeg.exe"
)

foreach ($c in $candidates) {
    if ($c -and (Test-Path $c -ErrorAction SilentlyContinue)) {
        $ffmpegPath = $c
        break
    }
}

$needInstall = $false

if ($ffmpegPath) {
    Write-Info "ffmpeg found at: $ffmpegPath"
    $features = Test-FFmpeg $ffmpegPath
    if ($features.OK) {
        Write-Info "ffmpeg features ........ OK  (drawtext$(if($features.HasNvenc){' + NVENC'}))"
    } else {
        Write-Warn "ffmpeg found but missing features (drawtext: $($features.HasDraw), NVENC: $($features.HasNvenc))."
        Write-Warn "The Gyan.FFmpeg full build includes all required features."
        $needInstall = $true
    }
} else {
    Write-Warn "ffmpeg not found."
    $needInstall = $true
}

if ($needInstall) {
    if (-not $hasWinget) {
        Write-Err "winget is needed to auto-install ffmpeg. Please install manually:"
        Write-Err "  https://www.gyan.dev/ffmpeg/builds/  (download ffmpeg-release-full.7z)"
        Write-Err "  Extract to C:\ffmpeg and add C:\ffmpeg\bin to your PATH."
        exit 1
    }

    if (Confirm-Step "Install FFmpeg (Gyan full build) via winget?") {
        Write-Info "Installing FFmpeg (Gyan.FFmpeg)..."
        winget install Gyan.FFmpeg --accept-package-agreements --accept-source-agreements

        # Refresh PATH
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                     [System.Environment]::GetEnvironmentVariable("Path", "User")

        # Locate new ffmpeg
        $ffmpegPath = (Get-Command ffmpeg -ErrorAction SilentlyContinue |
                       Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)

        if (-not $ffmpegPath) {
            # winget sometimes puts it in a non-PATH location – check common spots
            foreach ($c in @(
                "C:\ffmpeg\bin\ffmpeg.exe",
                "C:\Program Files\ffmpeg\bin\ffmpeg.exe",
                "$env:LOCALAPPDATA\Microsoft\WinGet\Links\ffmpeg.exe"
            )) {
                if (Test-Path $c) { $ffmpegPath = $c; break }
            }
        }

        if ($ffmpegPath) {
            $features = Test-FFmpeg $ffmpegPath
            if ($features.OK) {
                Write-Info "FFmpeg installed and verified."
            } else {
                Write-Warn "FFmpeg installed but feature check incomplete. It should still work."
            }
        } else {
            Write-Warn "FFmpeg installed but not found in PATH. Restart your terminal and try again."
        }
    } else {
        Write-Err "FFmpeg is required. Aborting."
        exit 1
    }
}

# ---------------------------------------------------------------------------
# 5. NVIDIA GPU check (optional info)
# ---------------------------------------------------------------------------
try {
    $nvsmi = & "nvidia-smi" --query-gpu=name --format=csv,noheader 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Info "NVIDIA GPU ............. $($nvsmi.Trim())  (NVENC available)"
    }
} catch {
    Write-Info "NVIDIA GPU ............. not detected (CPU encoding will be used unless --gpu skipped)"
}

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  Tesla Dashcam Composer - Setup Complete" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""
if ($pythonCmd) {
    Write-Info "Python   : $(& $pythonCmd --version 2>&1)"
}
if ($ffmpegPath) {
    Write-Info "FFmpeg   : $ffmpegPath"
}
Write-Host ""
Write-Info "You can now run:"
Write-Host "  python tesla_dashcam_composer.py --list"
Write-Host "  python tesla_dashcam_composer.py --all --gpu --crf 0"
Write-Host ""
