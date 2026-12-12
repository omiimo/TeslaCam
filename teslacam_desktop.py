"""Windowed desktop entry point. No CLI setup, discovery or account side effects."""

from teslacam.watch import Window, application


def main():
    app = application()
    win = Window()
    win.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
