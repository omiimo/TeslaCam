"""Windowed desktop entry point. No CLI setup, discovery or account side effects."""

from teslacam.desktop import DesktopWindow
from teslacam.watch import application


def main():
    app = application()
    win = DesktopWindow()
    win.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
