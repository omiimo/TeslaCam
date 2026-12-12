import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory, collect_submodules

root = Path(SPECPATH).parent
tools = Path(os.environ["TESLACAM_BUILD_TOOLS"])
notices = Path(os.environ["TESLACAM_BUILD_NOTICES"])
mac = sys.platform == "darwin"
suffix = "" if mac else ".exe"
datas = [(str(notices), "notices"), (str(root / "DESKTOP_GUIDE.md"), "notices")]
binaries = [(str(tools / (name + suffix)), "tools") for name in ("ffmpeg", "ffprobe")]
if not mac:
    datas, binaries = collect_delvewheel_libs_directory("av", datas=datas, binaries=binaries)
backend = "keyring.backends.macOS" if mac else "keyring.backends.Windows"
analysis = Analysis(
    [str(root / "teslacam_desktop.py")], pathex=[str(root)], binaries=binaries, datas=datas,
    hiddenimports=[backend, *collect_submodules("av")],
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6"],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="TeslaCam",
          console=False, upx=False, target_arch="arm64" if mac else None)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name="TeslaCam", upx=False)
if mac:
    app = BUNDLE(bundle, name="TeslaCam.app", bundle_identifier="local.teslacam.desktop",
                 info_plist={"CFBundleDisplayName": "TeslaCam", "NSHighResolutionCapable": True,
                             "LSMinimumSystemVersion": "14.0"})
