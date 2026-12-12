"""Car-relative positions shared by the player, exports and legacy CLI."""

from collections import namedtuple

CAMERAS = ('front', 'back', 'left_repeater', 'right_repeater', 'left_pillar', 'right_pillar')
SOURCE_FOLDERS = ('SavedClips', 'SentryClips', 'RecentClips')
FRONT_W, FRONT_H = 2896, 1876
SIDE_W, SIDE_H = 1448, 938
Rect = namedtuple('Rect', 'x y w h')


def even(n):
    return (n + 1) // 2 * 2


class Layout:
    """Keep pixels 1:1, including on smaller/older cameras. Align chroma origins."""

    def __init__(self, sizes):
        sizes = {k: (even(w), even(h)) for k, (w, h) in sizes.items()}
        fw, fh = sizes.get('front', (0, 0))
        sides = [sizes[k] for k in CAMERAS[1:] if k in sizes]
        sw = max([even((fw + 1) // 2), 2] + [w for w, _ in sides])
        sh = max([even((fh + 1) // 2), 2] + [h for _, h in sides])
        cw, ch = max(fw, 2 * sw), max(fh, 2 * sh)
        self.width, self.height = 2 * sw + cw, ch + sh
        self.cells = {
            'front': Rect(sw, 0, cw, ch), 'back': Rect(sw, ch, cw, sh),
            'left_repeater': Rect(0, 0, sw, sh), 'right_repeater': Rect(sw + cw, 0, sw, sh),
            'left_pillar': Rect(0, sh, sw, sh), 'right_pillar': Rect(sw + cw, sh, sw, sh),
            'info': Rect(0, ch, sw, sh), 'location': Rect(sw + cw, ch, sw, sh),
        }

    def tile(self, camera, w, h):
        cell = self.cells[camera]
        return Rect(cell.x + (cell.w - w) // 4 * 2, cell.y + (cell.h - h) // 4 * 2, w, h)
