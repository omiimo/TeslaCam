# Build the TeslaCam desktop app on your Apple Silicon Mac

**This is source code, not a compiled or Mac-verified application.** The ZIP contains the desktop code, the pinned Python dependencies, the native packaging inputs and offline synthetic tests. It has no recordings, account credentials, installed libraries, Windows executable, or Git checkout. `REVISION.txt` identifies the source revision.

**Builder requirements:** macOS 14 or newer on Apple Silicon; native arm64 Python 3.12 with `venv` and `pip`; Apple's Xcode Command Line Tools (`clang`, `make`, `lipo`, `otool`, `codesign`, `ditto`). Build on the Mac, not under Rosetta. Allow several GB of temporary space. Unzip the kit, open Terminal in its top-level directory, and run:

```sh
python3.12 -c "import platform; assert platform.machine() == 'arm64', 'Use native arm64 Python'"
xcode-select -p
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes -r packaging/requirements-macos-arm64.lock
python packaging/build_desktop.py
```

The install downloads **hash-pinned wheels** from PyPI, including Python bindings for Qt and FFmpeg. The packaging script fetches the FFmpeg **8.0.1** source archive from `ffmpeg.org`, verifies its pinned SHA-256, and compiles static FFmpeg and FFprobe helpers on the Mac. It may fetch the corresponding CPython license from the upstream CPython repository if the Python install lacks it. These downloads are builder dependencies, not runtime requirements. The script does not upload source, connect to GitHub Actions, publish a release or sign in to Google.

The result is `dist/TeslaCam-macOS-arm64.zip`. The `.app` is ad-hoc signed, **not Developer ID signed or notarized**. Only open builds you trust; do not disable Gatekeeper. To check the actual archive on the builder, not the source interpreter:

```sh
probe="$(mktemp -d)"
ditto -x -k dist/TeslaCam-macOS-arm64.zip "$probe"
codesign --verify --deep --strict "$probe/TeslaCam.app"
PATH=/usr/bin:/bin "$probe/TeslaCam.app/Contents/MacOS/TeslaCam" --bundle-smoke "$probe/smoke.txt"
cat "$probe/smoke.txt"
```

The offline smoke opens the real Qt window with generated footage, renders viewing and exact-rate lossless copies, and checks the local Private upload library. It does not import a real OAuth client or access a channel. Open `TeslaCam.app` normally for the owner launch check. For a clean-system check, copy only the verified archive to another compatible Mac without the build environment, unzip it and repeat the launch.

**Full source regression suite (optional for builders):** the synthetic fixture generator needs a *full* `ffmpeg` executable on PATH with lavfi, libx264 and AAC. The deliberately small bundled helper is not the fixture generator. If you choose to install a full developer FFmpeg, that installation may also require internet access. With it present, the tests themselves run offline:

```sh
QT_QPA_PLATFORM=offscreen TESLACAM_NATIVE_TEST=1 python -m unittest -v tests.test_catalog tests.test_export tests.test_watch tests.test_youtube
```

All media are generated temporarily. The Oracle decodes the finalized `.master.mp4` and checks every native camera crop at the original 24/36 fps and mixed-rate/gap boundaries, exact final durations, and decoded front PCM. API responses and vaults in the tests are simulated. No live upload is part of verification. See `DESKTOP_GUIDE.md` for using the finished app; the legacy CLI is not part of this desktop-only kit.

For native UI evidence on a Mac with a display, run `python -m tests.native_ui --scheme dark` or `--scheme light` without `QT_QPA_PLATFORM=offscreen`. Set `QT_SCALE_FACTOR` before starting the process to test a different scale. `--capture-dir` accepts an existing local directory for synthetic screenshots.
