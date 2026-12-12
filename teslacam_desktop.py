"""Windowed desktop entry point. No CLI setup, discovery or account side effects."""

import sys
from pathlib import Path

from teslacam.desktop import DesktopWindow
from teslacam.watch import application


def main():
    app = application()
    if len(sys.argv) in (3, 5) and sys.argv[1] == '--bundle-smoke':
        from teslacam.bundle_smoke import run
        if len(sys.argv) == 5 and (sys.argv[3] != '--capture-ui' or sys.argv[4] not in ('dark', 'light')):
            return 2
        return run(app, Path(sys.argv[2]), sys.argv[4] if len(sys.argv) == 5 else None)
    win = DesktopWindow()
    win.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
