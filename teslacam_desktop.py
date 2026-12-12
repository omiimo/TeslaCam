"""Windowed desktop entry point. No CLI setup, discovery or account side effects."""

import sys
from pathlib import Path

from teslacam.desktop import DesktopWindow
from teslacam.watch import application


def main():
    app = application()
    if len(sys.argv) == 3 and sys.argv[1] == '--bundle-smoke':
        from teslacam.bundle_smoke import run
        return run(app, Path(sys.argv[2]))
    win = DesktopWindow()
    win.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
