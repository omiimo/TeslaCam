"""One matched palette for native Qt surfaces, including inactive windows and popups."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QStyle, QStyleOptionButton


LIGHT = dict(window='#eef2f1', paper='#ffffff', alt='#e1e9e7', ink='#162c32', sub='#40585b',
             edge='#617677', primary='#145c60', on_primary='#ffffff', hover='#d1e5e1',
             focus='#004e92', focus_bg='#e2f1ff', off_bg='#dde4e3', off_ink='#4f6063',
             tip='#193138', tip_ink='#ffffff', shadow='#293b40')
DARK = dict(window='#182328', paper='#223136', alt='#2a3c41', ink='#edf5f4', sub='#b6c9c8',
            edge='#859b9e', primary='#a1ded2', on_primary='#102f2d', hover='#354e52',
            focus='#ffd284', focus_bg='#443927', off_bg='#2c3b40', off_ink='#b7c6c7',
            tip='#e2f1ec', tip_ink='#18282c', shadow='#0c1316')


def primary(button, active=True):
    if button.property('primary') != active:
        button.setProperty('primary', active)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()


def heading(text, level=1):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    font = QFont(QApplication.font())
    font.setPointSizeF(font.pointSizeF() * (1.55 if level == 1 else 1.15))
    font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)
    return label


class CheckBox(QCheckBox):
    """Keep the native interaction and glyph location, but use our contrasting outline and tick."""

    def indicator_rect(self):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        return self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)

    def paintEvent(self, event):
        super().paintEvent(event)
        box = QRectF(self.indicator_rect()).adjusted(.6, .6, -.6, -.6)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        checked = self.isChecked()
        p.setBrush(pal.highlight() if checked and self.isEnabled() else pal.button())
        p.setPen(QPen(pal.mid().color(), 1.7))
        p.drawRoundedRect(box, 2, 2)
        if checked:
            path = QPainterPath()
            x, y, w, h = box.getRect()
            path.moveTo(x+w*.16, y+h*.52)
            path.lineTo(x+w*.42, y+h*.77)
            path.lineTo(x+w*.86, y+h*.22)
            p.setPen(QPen(pal.highlightedText().color() if self.isEnabled() else pal.buttonText().color(),
                          2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)


def fit_dialog(dialog, width, height):
    parent = dialog.parentWidget()
    if parent and parent.isVisible():
        if parent.windowHandle():
            dialog.setScreen(parent.windowHandle().screen())
        width, height = min(width, max(360, parent.width()-24)), min(height, max(320, parent.height()-24))
    available = dialog.screen().availableGeometry().size()
    dialog.resize(min(width, available.width()-30), min(height, available.height()-60))


def apply_colors(app, scheme):
    c = DARK if scheme == Qt.ColorScheme.Dark else LIGHT
    pal = QPalette()
    r = QPalette.ColorRole
    roles = {r.Window: 'window', r.WindowText: 'ink', r.Base: 'paper', r.AlternateBase: 'alt', r.Text: 'ink',
             r.Button: 'paper', r.ButtonText: 'ink', r.BrightText: 'tip_ink', r.Link: 'focus',
             r.LinkVisited: 'sub', r.Highlight: 'primary', r.HighlightedText: 'on_primary', r.Accent: 'primary',
             r.PlaceholderText: 'sub', r.ToolTipBase: 'tip', r.ToolTipText: 'tip_ink', r.Light: 'paper',
             r.Midlight: 'hover', r.Mid: 'edge', r.Dark: 'edge', r.Shadow: 'shadow'}
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
        chosen = roles.copy()
        if group == QPalette.ColorGroup.Disabled:
            chosen.update({r.Text: 'off_ink', r.WindowText: 'off_ink', r.ButtonText: 'off_ink',
                           r.Button: 'off_bg', r.Base: 'off_bg', r.Highlight: 'off_bg', r.HighlightedText: 'off_ink'})
        for role, token in chosen.items():
            pal.setColor(group, role, QColor(c[token]))
    app.setPalette(pal)
    app.setStyleSheet("""
QMainWindow, QDialog, QMessageBox, QInputDialog { background: %(window)s; color: %(ink)s; }
QWidget#sheet, QFrame#sheet { background: %(paper)s; color: %(ink)s; border-radius: 6px; }
QLabel[muted="true"] { color: %(sub)s; }
QPushButton { color: %(ink)s; background: %(paper)s; border: 1px solid %(edge)s;
    border-radius: 5px; padding: 6px 12px; min-height: 1.2em; }
QPushButton:hover, QPushButton:checked { background: %(hover)s; }
QPushButton[primary="true"], QPushButton#primary { color: %(on_primary)s; background: %(primary)s;
    border: 1px solid %(primary)s; font-weight: 600; }
QPushButton:focus, QPushButton[primary="true"]:focus, QPushButton#primary:focus {
    background: %(focus_bg)s; color: %(focus)s; border: 3px solid %(focus)s; padding: 4px 10px; }
QPushButton:pressed { background: %(hover)s; color: %(ink)s; }
QPushButton:disabled, QPushButton[primary="true"]:disabled, QPushButton#primary:disabled {
    color: %(off_ink)s; background: %(off_bg)s; border: 1px dashed %(edge)s; }
QToolButton { color: %(ink)s; background: transparent; border: 2px solid transparent; padding: 3px 4px; }
QToolButton:hover, QToolButton:checked { color: %(ink)s; background: %(hover)s; }
QToolButton:focus { color: %(focus)s; background: %(focus_bg)s; border: 2px solid %(focus)s; border-radius: 3px; }
QLineEdit, QComboBox, QAbstractSpinBox, QTextEdit { color: %(ink)s; background: %(paper)s;
    selection-color: %(on_primary)s; selection-background-color: %(primary)s;
    border: 1px solid %(edge)s; border-radius: 4px; padding: 5px 7px; min-height: 1.3em; }
QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QAbstractSpinBox:focus {
    border: 3px solid %(focus)s; padding: 3px 5px; }
QLineEdit:disabled, QComboBox:disabled { color: %(off_ink)s; background: %(off_bg)s; border: 1px dashed %(edge)s; }
QAbstractItemView { color: %(ink)s; background: %(paper)s; alternate-background-color: %(alt)s;
    selection-background-color: %(primary)s; selection-color: %(on_primary)s; border: 1px solid %(edge)s; }
QAbstractItemView:focus { border: 2px solid %(focus)s; }
QTreeView::item { min-height: 1.8em; padding: 2px; }
QTreeView::item:selected, QComboBox QAbstractItemView::item:selected {
    background: %(primary)s; color: %(on_primary)s; }
QHeaderView::section { color: %(ink)s; background: %(alt)s; border: none; padding: 6px; }
QGroupBox { color: %(ink)s; border: 1px solid %(edge)s; border-radius: 5px; margin-top: 0.9em; padding-top: 0.6em; }
QGroupBox::title { subcontrol-origin: margin; left: 9px; padding: 0 4px; }
QCheckBox, QRadioButton { color: %(ink)s; border: 2px solid transparent; padding: 2px; spacing: 7px; }
QCheckBox:disabled, QRadioButton:disabled { color: %(off_ink)s; }
QCheckBox:focus, QRadioButton:focus { border-color: %(focus)s; border-radius: 3px; }
QCheckBox::indicator { width: 1.2em; height: 1.2em; }
QSlider { min-height: 19px; border: 2px solid transparent; padding: 0 2px; }
QSlider:focus { border: 2px solid %(focus)s; border-radius: 4px; }
QSlider::groove:horizontal { height: 5px; background: %(edge)s; }
QSlider::sub-page:horizontal, QSlider::handle:horizontal { background: %(primary)s; }
QSlider::handle:horizontal { width: 15px; margin: -5px 0; border-radius: 6px; }
QProgressBar { background: %(paper)s; color: %(ink)s; border: 1px solid %(edge)s;
    border-radius: 3px; min-height: 8px; max-height: 12px; qproperty-textVisible: false; }
QProgressBar::chunk { background: %(primary)s; }
QScrollArea { border: 0; } QSplitter::handle { background: %(window)s; }
QMenu, QToolTip { color: %(ink)s; background: %(paper)s; border: 1px solid %(edge)s; padding: 4px; }
QMenu::item:selected { background: %(primary)s; color: %(on_primary)s; }
QToolTip { color: %(tip_ink)s; background: %(tip)s; }
""" % c)


def install(app):
    app.setStyle('Fusion')
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    font.setPointSizeF(max(11., font.pointSizeF(), app.font().pointSizeF()))
    app.setFont(font)
    apply_colors(app, app.styleHints().colorScheme())
    if not app.property('teslacamThemeInstalled'):
        app.styleHints().colorSchemeChanged.connect(lambda scheme: apply_colors(app, scheme))
        app.setProperty('teslacamThemeInstalled', True)
