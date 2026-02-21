#!/bin/bash
# =============================================================================
# Tesla Dashcam Composer – macOS Dependency Installer
# =============================================================================
# Installs Homebrew (if needed) and ffmpeg with full features (drawtext,
# VideoToolbox HEVC encoding for Apple Silicon).
#
# Usage:  bash setup_mac.sh          (interactive)
#         bash setup_mac.sh --auto   (non-interactive, auto-accept)
# =============================================================================

set -e

AUTO=false
[[ "$1" == "--auto" ]] && AUTO=true

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; }

confirm() {
    if $AUTO; then return 0; fi
    read -rp "$1 [Y/n] " answer
    case "$answer" in
        [nN]*) return 1 ;;
        *) return 0 ;;
    esac
}

# ---------------------------------------------------------------------------
# 1. Check platform
# ---------------------------------------------------------------------------
if [[ "$(uname -s)" != "Darwin" ]]; then
    error "This script is for macOS only. Use setup_windows.ps1 on Windows."
    exit 1
fi

ARCH=$(uname -m)
info "macOS detected  (arch: $ARCH)"

# ---------------------------------------------------------------------------
# 2. Xcode Command Line Tools
# ---------------------------------------------------------------------------
if ! xcode-select -p &>/dev/null; then
    warn "Xcode Command Line Tools not found."
    if confirm "Install Xcode Command Line Tools?"; then
        info "Installing Xcode CLT (a system dialog may appear)..."
        xcode-select --install 2>/dev/null || true
        # Wait for installation
        until xcode-select -p &>/dev/null; do
            sleep 5
        done
        info "Xcode CLT installed."
    else
        error "Xcode CLT required. Aborting."
        exit 1
    fi
else
    info "Xcode Command Line Tools ... OK"
fi

# ---------------------------------------------------------------------------
# 3. Homebrew
# ---------------------------------------------------------------------------
BREW=""
if command -v brew &>/dev/null; then
    BREW=$(command -v brew)
elif [[ -x /opt/homebrew/bin/brew ]]; then
    BREW=/opt/homebrew/bin/brew
elif [[ -x /usr/local/bin/brew ]]; then
    BREW=/usr/local/bin/brew
fi

if [[ -z "$BREW" ]]; then
    warn "Homebrew not found."
    if confirm "Install Homebrew? (requires sudo)"; then
        info "Installing Homebrew..."
        /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
        # Determine brew path after install
        if [[ -x /opt/homebrew/bin/brew ]]; then
            BREW=/opt/homebrew/bin/brew
        elif [[ -x /usr/local/bin/brew ]]; then
            BREW=/usr/local/bin/brew
        fi
        # Add to current shell
        eval "$($BREW shellenv)"
        info "Homebrew installed."
    else
        error "Homebrew is required to install ffmpeg. Aborting."
        exit 1
    fi
else
    eval "$($BREW shellenv)"
    info "Homebrew ............... OK  ($BREW)"
fi

# ---------------------------------------------------------------------------
# 4. Python 3
# ---------------------------------------------------------------------------
if command -v python3 &>/dev/null; then
    PY_VER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    info "Python ................. OK  (python3 $PY_VER)"
else
    warn "Python 3 not found."
    if confirm "Install Python 3 via Homebrew?"; then
        $BREW install python
        info "Python 3 installed."
    else
        error "Python 3.7+ is required. Aborting."
        exit 1
    fi
fi

# ---------------------------------------------------------------------------
# 5. FFmpeg (full build with drawtext + VideoToolbox)
# ---------------------------------------------------------------------------
check_ffmpeg_features() {
    local ff="$1"
    local has_drawtext=false
    local has_vt=false
    if "$ff" -hide_banner -filters 2>&1 | grep -q drawtext; then
        has_drawtext=true
    fi
    if "$ff" -hide_banner -encoders 2>&1 | grep -q hevc_videotoolbox; then
        has_vt=true
    fi
    $has_drawtext && $has_vt
}

FFMPEG_PATH=""
if command -v ffmpeg &>/dev/null; then
    FFMPEG_PATH=$(command -v ffmpeg)
elif [[ -x /opt/homebrew/bin/ffmpeg ]]; then
    FFMPEG_PATH=/opt/homebrew/bin/ffmpeg
fi

NEED_INSTALL=false

if [[ -n "$FFMPEG_PATH" ]]; then
    info "ffmpeg found at: $FFMPEG_PATH"
    if check_ffmpeg_features "$FFMPEG_PATH"; then
        info "ffmpeg features ........ OK  (drawtext + VideoToolbox)"
    else
        warn "ffmpeg is missing required features (drawtext and/or VideoToolbox)."
        warn "The 'ffmpeg-full' formula from homebrew-ffmpeg tap is needed."
        NEED_INSTALL=true
    fi
else
    warn "ffmpeg not found."
    NEED_INSTALL=true
fi

if $NEED_INSTALL; then
    if confirm "Install ffmpeg-full (with all codecs, drawtext, VideoToolbox)?"; then
        info "Adding homebrew-ffmpeg tap..."
        $BREW tap homebrew-ffmpeg/ffmpeg 2>/dev/null || true

        # Remove base ffmpeg if present (conflicts with ffmpeg-full)
        if $BREW list ffmpeg &>/dev/null 2>&1; then
            info "Removing base ffmpeg formula (replaced by ffmpeg-full)..."
            $BREW uninstall ffmpeg 2>/dev/null || true
        fi

        info "Installing ffmpeg-full (this may take a few minutes)..."
        $BREW install homebrew-ffmpeg/ffmpeg/ffmpeg-full

        # Link if not already linked
        $BREW link ffmpeg-full 2>/dev/null || true

        # Verify
        eval "$($BREW shellenv)"
        FFMPEG_PATH=$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)
        if check_ffmpeg_features "$FFMPEG_PATH"; then
            info "ffmpeg-full installed and verified."
        else
            error "ffmpeg installed but feature check failed. Please report this issue."
            exit 1
        fi
    else
        error "ffmpeg with drawtext + VideoToolbox is required. Aborting."
        exit 1
    fi
fi

# ---------------------------------------------------------------------------
# 6. Verify native architecture (ARM64 on Apple Silicon)
# ---------------------------------------------------------------------------
if [[ "$ARCH" == "arm64" ]]; then
    FILE_INFO=$(file "$FFMPEG_PATH" 2>/dev/null || true)
    if echo "$FILE_INFO" | grep -q "arm64"; then
        info "ffmpeg binary .......... OK  (native ARM64 – full M-chip GPU)"
    elif echo "$FILE_INFO" | grep -q "x86_64"; then
        warn "ffmpeg is x86_64 (Rosetta). VideoToolbox may not work at full speed."
        warn "Consider reinstalling: brew reinstall ffmpeg-full"
    fi
fi

# ---------------------------------------------------------------------------
# 7. Shell profile (ensure brew is in PATH for future sessions)
# ---------------------------------------------------------------------------
SHELL_PROFILE=""
if [[ -n "$ZSH_VERSION" ]] || [[ "$SHELL" == */zsh ]]; then
    SHELL_PROFILE="$HOME/.zprofile"
elif [[ -n "$BASH_VERSION" ]] || [[ "$SHELL" == */bash ]]; then
    SHELL_PROFILE="$HOME/.bash_profile"
fi

if [[ -n "$SHELL_PROFILE" ]]; then
    if ! grep -q 'brew shellenv' "$SHELL_PROFILE" 2>/dev/null; then
        if confirm "Add Homebrew to PATH in $SHELL_PROFILE?"; then
            echo '' >> "$SHELL_PROFILE"
            echo '# Homebrew' >> "$SHELL_PROFILE"
            echo "eval \"\$($BREW shellenv)\"" >> "$SHELL_PROFILE"
            info "Homebrew PATH added to $SHELL_PROFILE"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo "=============================================="
echo "  Tesla Dashcam Composer – Setup Complete"
echo "=============================================="
echo ""
info "Python 3 : $(python3 --version 2>&1)"
info "FFmpeg   : $FFMPEG_PATH"
info "Arch     : $ARCH"
echo ""
info "You can now run:"
echo "  python3 tesla_dashcam_composer.py --list"
echo "  python3 tesla_dashcam_composer.py --all --gpu --crf 0"
echo ""
