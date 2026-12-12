"""Recording filename conventions, also usable by the Python 3.7 CLI."""

import re
from .layout import CAMERAS

STAMP = r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}'
FOLDER = re.compile(r'^(\d{4}-\d{2}-\d{2})(_\d{2}-\d{2}-\d{2})?$')
FILE = re.compile(rf"({STAMP})-({'|'.join(CAMERAS)})\.mp4$", re.I | re.ASCII)
