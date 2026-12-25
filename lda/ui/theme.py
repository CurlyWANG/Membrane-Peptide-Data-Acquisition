"""Visual theme: light (default) and dark palettes, one stylesheet, drawn icons.

Layout language follows the lab's reference mockup: white cards with a tinted header strip
on a light grey canvas, one instrument-blue accent, green for start/run, red for record/stop,
blue voltage and purple current traces.
"""
from __future__ import annotations

import math
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication

LIGHT = {
    "window": "#EEF1F5", "surface": "#FFFFFF", "surface_alt": "#F6F8FA", "header": "#EAF0F7",
    "border": "#D9DFE6", "border_strong": "#C3CBD5", "text": "#1B2430", "muted": "#5D6977", "faint": "#99A3AF",
    "accent": "#1F5FC8", "accent_soft": "#E8F0FC", "on_accent": "#FFFFFF",
    "rec": "#D0342C", "rec_soft": "#FCEAE9", "armed": "#B46A00", "armed_soft": "#FFF1DB",
    "ok": "#2E8B47", "ok_soft": "#E5F4E8", "ok_border": "#A6D4B0", "sim": "#6B4FA8", "sim_soft": "#EFEAF8",
    "plot_bg": "#FFFFFF", "plot_fg": "#4E5A68", "grid": 40, "trace_v": "#1F5FC8", "trace_i": "#8E35CF",
}
DARK = {
    "window": "#16191D", "surface": "#1F2328", "surface_alt": "#1A1D21", "header": "#252A31",
    "border": "#30363E", "border_strong": "#424A54", "text": "#E3E7EC", "muted": "#9AA3AD", "faint": "#6B747E",
    "accent": "#6EA6E6", "accent_soft": "#1F3247", "on_accent": "#0E1A27",
    "rec": "#EE6257", "rec_soft": "#3B2321", "armed": "#E6A445", "armed_soft": "#3A2D18",
    "ok": "#62BD86", "ok_soft": "#1C3326", "ok_border": "#2F5A3D", "sim": "#B39CEB", "sim_soft": "#2C2440",
    "plot_bg": "#121418", "plot_fg": "#8E979F", "grid": 48, "trace_v": "#6EA6E6", "trace_i": "#C08AF0",
}


class Theme:
    def __init__(self, name: str = "light"):
        self.name = name if name in ("light", "dark") else "light"
        self.c = DARK if self.name == "dark" else LIGHT

    def __getitem__(self, key):
        return self.c[key]

    def _write_arrow(self, up: bool = False) -> str:
        from .. import paths
        path = paths.sub_dir("ui") / f"arrow3-{'up' if up else 'down'}-{self.name}.png"
        if not path.exists():
            pm = QPixmap(27, 18)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            pts = [(3, 15), (24, 15), (13.5, 4)] if up else [(3, 4), (24, 4), (13.5, 15)]
            pp = QPainterPath(QPointF(*pts[0]))
            for x, y in pts[1:]:
                pp.lineTo(x, y)
            pp.closeSubpath()
            p.fillPath(pp, QColor(self.c["muted"]))
            p.end()
            pm.save(str(path))
        return path.as_posix()

    def _write_check(self) -> str:
        from .. import paths
        path = paths.sub_dir("ui") / "check-white.png"
        if not path.exists():
            pm = QPixmap(36, 36)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#FFFFFF"), 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            pp = QPainterPath(QPointF(8, 19))
            pp.lineTo(15, 26)
            pp.lineTo(28, 10)
            p.drawPath(pp)
            p.end()
            pm.save(str(path))
        return path.as_posix()

    def apply(self, app: QApplication) -> None:
        self.arrow_path = self._write_arrow()
        self.arrow_up = self._write_arrow(up=True)
        self.check_path = self._write_check()
        app.setStyle("Fusion")
        if sys.platform == "win32":
            font = app.font()
            font.setFamily("Segoe UI")
            app.setFont(font)
        c = self.c
        pal = QPalette()
        for role, key in ((QPalette.Window, "window"), (QPalette.WindowText, "text"), (QPalette.Base, "surface"),
                          (QPalette.AlternateBase, "surface_alt"), (QPalette.Text, "text"),
                          (QPalette.Button, "surface"), (QPalette.ButtonText, "text"),
                          (QPalette.Highlight, "accent"), (QPalette.HighlightedText, "on_accent"),
                          (QPalette.ToolTipBase, "surface"), (QPalette.ToolTipText, "text"),
                          (QPalette.PlaceholderText, "faint")):
            pal.setColor(role, QColor(c[key]))
        for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
            pal.setColor(QPalette.Disabled, role, QColor(c["faint"]))
        app.setPalette(pal)
        app.setStyleSheet(self.stylesheet())

    def stylesheet(self) -> str:
        c = self.c
        return f"""
QMainWindow, QDialog {{ background: {c['window']}; }}
QToolTip {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border_strong']}; padding: 4px 6px; }}

QWidget#topBar {{ background: transparent; }}
QWidget#stripCard {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QWidget#quickPanels QPushButton {{ padding: 3px 7px; }}
QWidget#sessionBar {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QPushButton#stopAll {{ background: {c['rec']}; color: #FFFFFF; font-weight: 700; font-size: 13px; padding: 6px 16px;
    border: 1px solid {c['rec']}; border-radius: 8px; }}
QPushButton#stopAll:hover {{ background: {c['rec']}; border-color: {c['text']}; }}
QPushButton#stopAll:pressed {{ background: {c['rec_soft']}; color: {c['rec']}; }}
QWidget#navBar {{ background: {c['surface']}; border-right: 1px solid {c['border']}; }}
QToolButton#nav {{ border: none; border-radius: 2px; padding: 6px 12px; color: {c['muted']}; font-size: 12px; }}
QToolButton#nav:hover {{ background: {c['surface_alt']}; }}
QToolButton#nav:checked {{ background: {c['accent_soft']}; color: {c['accent']}; font-weight: 600; }}

QWidget#navBar {{ border: 0; border-bottom: 1px solid {c['border']}; }}
QToolButton#nav:checked {{ background: {c['surface']}; border-bottom: 2px solid {c['accent']}; color: {c['accent']}; }}
QWidget#sessionBar {{ border: none; }}
QFrame#segGroup {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 8px; }}
QFrame#segDivider {{ background: {c['border']}; border: none; }}
QFrame#controlTile {{ background: transparent; border: none; border-radius: 0; }}
QFrame#controlTile[edge="first"] {{ border-top-left-radius: 7px; border-bottom-left-radius: 7px; }}
QFrame#controlTile[edge="last"] {{ border-top-right-radius: 7px; border-bottom-right-radius: 7px; }}
QFrame#controlTile[state="ok"] {{ background: {c['ok_soft']}; }}
QFrame#controlTile[state="armed"] {{ background: {c['armed_soft']}; }}
QFrame#controlTile[state="rec"] {{ background: {c['rec_soft']}; }}
QFrame#controlTile[state="run"] {{ background: {c['accent_soft']}; }}
QFrame#controlTile QLabel#caption {{ font-size: 11px; color: {c['muted']}; background: transparent; }}
QFrame#controlTile QPushButton, QFrame#controlTile QToolButton#bar, QFrame#controlTile QPushButton:disabled,
QFrame#controlTile QToolButton#bar:disabled, QFrame#controlTile QPushButton:hover, QFrame#controlTile QToolButton#bar:hover,
QFrame#controlTile QPushButton:pressed, QFrame#controlTile QPushButton:checked {{
    text-align: left; background: transparent; border: none; padding: 0px 2px; font-weight: 600; min-height: 23px; }}
QFrame#controlTile QPushButton {{ color: {c['text']}; }}
QFrame#controlTile QPushButton:disabled, QFrame#controlTile QToolButton#bar:disabled {{ color: {c['faint']}; }}
QFrame#controlTile QPushButton:hover, QFrame#controlTile QToolButton#bar:hover {{ color: {c['accent']}; }}
QFrame#controlTile QPushButton#monitor:checked {{ color: {c['ok']}; }}
QFrame#controlTile QPushButton#arm:checked {{ color: {c['accent']}; }}
QFrame#controlTile QPushButton#zero {{ color: {c['armed']}; padding: 0px 4px; }}
QFrame#controlTile QPushButton#zero:disabled {{ color: {c['faint']}; }}
QFrame#controlTile QPushButton#record:checked {{ color: {c['text']}; }}
QFrame#controlTile QToolButton#bar, QFrame#controlTile QToolButton#bar:hover, QFrame#controlTile QToolButton#bar:disabled {{ padding: 0px 32px 0px 13px; min-height: 20px; }}
QToolButton#bar::menu-button {{ border: none; width: 16px; }}
QWidget#sessionBar QLabel#caption {{ font-size: 11px; }}
QWidget#sessionBar QLineEdit, QWidget#sessionBar QComboBox, QWidget#sessionBar QSpinBox {{ min-height: 20px; }}
QFrame#card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QWidget#cardBody {{ background: transparent; }}
QWidget#cardHeader {{ background: {c['surface']}; border: none; border-bottom: 1px solid {c['border']};
    border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QLabel#cardTitle {{ font-weight: 600; font-size: 13px; color: {c['text']}; background: transparent; }}
QLabel#caption {{ color: {c['muted']}; font-size: 11px; }}
QLabel#muted {{ color: {c['muted']}; }}
QLabel#faint {{ color: {c['faint']}; }}
QLabel#section {{ color: {c['muted']}; font-weight: 600; padding-top: 4px; }}
QLabel#errorText {{ color: {c['rec']}; }}
QLabel#bigValue {{ font-size: 20px; font-weight: 600; }}
QLabel#pageTitle {{ font-size: 18px; font-weight: 600; padding: 4px; }}
QLabel#emptyState {{ color: {c['muted']}; font-size: 13px; background: {c['surface']}; border: 1px dashed {c['border_strong']};
    border-radius: 6px; padding: 24px; }}
QListWidget#fileList {{ border: none; background: transparent; outline: none; }}
QListWidget#settingsNav {{ background: {c['surface_alt']}; }}
QListWidget#settingsNav::item {{ padding: 7px; }}
QLabel#valueName, QLabel#valueBig {{ border-bottom: 1px solid {c['surface_alt']}; padding: 3px 0; }}
QLabel#valueName {{ color: {c['muted']}; }}
QLabel#valueBig {{ font-size: 15px; font-weight: 600; color: {c['text']}; }}
QWidget#ampStrip {{ background: {c['surface_alt']}; border-top: 1px solid {c['border']}; }}
QGraphicsView#preview {{ border: 1px solid {c['border']}; border-radius: 4px; background: {c['surface_alt']}; }}
QLabel#aoValue {{ background: {c['accent_soft']}; border: 1px solid {c['border']}; border-radius: 4px;
    color: {c['accent']}; font-size: 17px; font-weight: 700; padding: 2px 10px; }}
QLabel#trialStatus {{ background: {c['surface_alt']}; border: 1px solid {c['border']}; border-radius: 4px; padding: 4px; }}
QLabel#pill {{ border-radius: 9px; padding: 2px 9px; font-weight: 600; }}
QLabel#pill[state="sim"] {{ background: {c['sim_soft']}; color: {c['sim']}; }}
QLabel#pill[state="ok"] {{ background: {c['ok_soft']}; color: {c['ok']}; }}
QLabel#pill[state="armed"] {{ background: {c['armed_soft']}; color: {c['armed']}; }}
QLabel#pill[state="rec"] {{ background: {c['rec_soft']}; color: {c['rec']}; }}
QLabel#pill[state="idle"] {{ background: {c['surface_alt']}; color: {c['muted']}; }}
QLabel#pill[state="error"] {{ background: {c['rec']}; color: #FFFFFF; }}
QWidget#topBar QComboBox {{ min-height: 20px; padding-top: 2px; padding-bottom: 2px; }}

QPushButton, QToolButton#bar {{ padding: 5px 12px; border: 1px solid {c['border_strong']}; border-radius: 5px;
    background: {c['surface']}; color: {c['text']}; }}
QPushButton:hover, QToolButton#bar:hover {{ background: {c['surface_alt']}; }}
QPushButton:pressed {{ background: {c['accent_soft']}; }}
QPushButton:disabled, QToolButton#bar:disabled {{ color: {c['faint']}; border-color: {c['border']}; background: {c['surface_alt']}; }}
QPushButton#big, QPushButton#monitor, QPushButton#record {{ padding: 6px 12px; font-weight: 600; }}
QPushButton#monitor {{ background: {c['ok_soft']}; border-color: {c['ok_border']}; }}
QPushButton#monitor:checked {{ background: {c['ok']}; color: #FFFFFF; border-color: {c['ok']}; }}
QPushButton#record:checked {{ background: {c['rec_soft']}; color: {c['rec']}; border-color: {c['rec']}; }}
QPushButton#arm:checked {{ background: {c['armed_soft']}; color: {c['armed']}; border-color: {c['armed']}; }}
QPushButton#run {{ background: {c['ok_soft']}; border-color: {c['ok_border']}; font-weight: 600; }}
QPushButton#run:hover {{ background: {c['ok_soft']}; border-color: {c['ok']}; }}
QPushButton#run:disabled {{ background: {c['surface_alt']}; border-color: {c['border']}; }}
QPushButton#primary {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; font-weight: 600; }}
QPushButton#primary:disabled {{ background: {c['border']}; border-color: {c['border']}; color: {c['faint']}; }}
QPushButton#flat, QToolButton#flat {{ border: none; background: transparent; padding: 3px; }}
QPushButton#flat:hover, QToolButton#flat:hover {{ background: {c['surface_alt']}; border-radius: 4px; }}
QPushButton#seg, QToolButton#seg {{ border-radius: 0; padding: 4px 14px; border: 1px solid {c['border_strong']};
    background: {c['surface']}; color: {c['text']}; }}
QToolButton#seg {{ padding: 4px 12px; }}
QPushButton#seg:checked, QToolButton#seg:checked {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; }}
QToolButton#chip {{ border: 1px solid {c['border_strong']}; border-radius: 4px; padding: 2px 8px; background: {c['surface']}; }}
QToolButton#chip:hover {{ background: {c['accent_soft']}; border-color: {c['accent']}; }}
QToolButton#jump {{ border: none; border-radius: 4px; padding: 3px 8px; color: {c['muted']}; }}
QToolButton#jump:hover {{ background: {c['surface_alt']}; color: {c['text']}; }}
QToolButton#jump:checked {{ background: {c['accent_soft']}; color: {c['accent']}; font-weight: 600; border: none; }}
QToolButton {{ padding: 4px 6px; border: 1px solid transparent; border-radius: 4px; color: {c['text']}; }}
QToolButton:hover {{ background: {c['surface_alt']}; border-color: {c['border']}; }}
QToolButton:checked {{ background: {c['accent_soft']}; border-color: {c['accent']}; }}
QToolButton#tool {{ border: 1px solid {c['border_strong']}; background: {c['surface']}; padding: 4px; }}
QToolButton#tool:checked {{ background: {c['accent_soft']}; border-color: {c['accent']}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#bar::menu-button {{ border-left: 1px solid {c['border']}; width: 18px; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QDateTimeEdit {{
    border: 1px solid {c['border_strong']}; border-radius: 4px; padding: 2px 6px; background: {c['surface']};
    color: {c['text']}; selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; min-height: 20px; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {c['accent']}; }}
QDoubleSpinBox[pending="true"] {{ color: {c['armed']}; border-color: {c['armed']}; background: {c['armed_soft']}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {c['faint']}; background: {c['surface_alt']}; }}
QLineEdit[readOnly="true"] {{ background: {c['surface_alt']}; }}
QAbstractSpinBox {{ padding-right: 6px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0px; border: none; }}
QAbstractSpinBox::up-arrow, QAbstractSpinBox::down-arrow {{ width: 0px; height: 0px; }}
QComboBox {{ padding-right: 20px; }}
QComboBox::drop-down {{ border: none; width: 20px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{self.arrow_path}"); width: 9px; height: 6px; margin-right: 6px; }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    selection-background-color: {c['accent_soft']}; selection-color: {c['text']}; }}

QTabWidget#bottomTabs::pane {{ border: 1px solid {c['border']}; border-radius: 0 6px 6px 6px; background: {c['window']}; top: -1px; }}
QTabWidget#bottomTabs > QTabBar::tab {{ padding: 6px 18px; border: 1px solid {c['border']}; border-bottom: none;
    background: {c['surface_alt']}; color: {c['muted']}; margin-right: 2px; border-top-left-radius: 5px; border-top-right-radius: 5px; }}
QTabWidget#bottomTabs > QTabBar::tab:selected {{ background: {c['surface']}; color: {c['accent']}; font-weight: 600; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {c['border']}; top: -1px; }}
QTabBar::tab {{ padding: 6px 10px; border: none; border-bottom: 2px solid transparent; color: {c['muted']}; background: transparent; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom-color: {c['accent']}; font-weight: 600; }}

QTableWidget, QTableView, QListWidget, QTreeWidget {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 4px;
    gridline-color: {c['border']}; selection-background-color: {c['accent_soft']}; selection-color: {c['text']}; }}
QTableWidget#plain, QListWidget#plain {{ border: none; }}
QDialog#cycleOptions {{ background: {c['surface']}; }}
QLabel#cycleTitle {{ color: {c['text']}; font-size: 20px; font-weight: 600; }}
QFrame#cycleSheet {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; border-radius: 5px; }}
QDialog#cycleOptions QPushButton#cycleTool, QDialog#cycleOptions QPushButton#cycleSecondary {{
    padding: 4px 8px; background: transparent; border: 1px solid transparent; color: {c['muted']}; }}
QDialog#cycleOptions QPushButton#cycleTool:hover, QDialog#cycleOptions QPushButton#cycleSecondary:hover {{
    background: {c['surface_alt']}; border-color: {c['border']}; color: {c['text']}; }}
QDialog#cycleOptions QPushButton#cycleTool:focus, QDialog#cycleOptions QPushButton#cycleSecondary:focus {{ border-color: {c['accent']}; }}
QDialog#cycleOptions QPushButton#cycleTool:disabled {{ color: {c['faint']}; }}
QTableWidget#cycleSequence {{ border: 0; border-radius: 0; alternate-background-color: {c['surface_alt']}; }}
QTableWidget#cycleSequence::item {{ padding: 0 14px; }}
QTableWidget#cycleSequence::item:selected {{ background: {c['accent_soft']}; color: {c['accent']}; }}
QTableWidget#cycleSequence QHeaderView::section:horizontal {{ padding: 4px 14px; background: {c['header']};
    font-weight: 600; color: {c['text']}; border-top: 1px solid {c['border']}; border-bottom: 1px solid {c['border']}; }}
QTableWidget#cycleSequence QHeaderView::section:vertical {{ padding: 0 3px; background: {c['surface_alt']};
    color: {c['muted']}; border: none; border-right: 1px solid {c['border']}; }}
QTableWidget#cycleSequence QTableCornerButton::section {{ background: {c['header']}; border: 1px solid {c['border']}; }}
QFrame#cycleSide {{ background: {c['surface_alt']}; border: none; border-right: 1px solid {c['border']}; }}
QListWidget#cycleSaved {{ border: none; background: transparent; outline: none; }}
QFrame#cycleStrip {{ border-top: 1px solid {c['border']}; background: transparent; }}
QLabel#cycleChip {{ background: {c['accent_soft']}; color: {c['accent']}; border-radius: 9px; padding: 2px 9px; font-weight: 600; }}
QLabel#cycleChipEdited {{ background: {c['armed_soft']}; color: {c['armed']}; border-radius: 9px; padding: 2px 9px; font-weight: 600; }}
QDialog#cycleOptions QPushButton#cycleSmall {{ padding: 3px 10px; }}
QFrame#cycleFooter {{ background: {c['surface_alt']}; border-top: 1px solid {c['border']}; }}
QHeaderView::section {{ background: {c['surface_alt']}; color: {c['muted']}; border: none; border-bottom: 1px solid {c['border']};
    padding: 4px 6px; }}
QListWidget::item {{ padding: 3px 6px; }}
QProgressBar {{ border: none; background: {c['surface_alt']}; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 2px; }}

QStatusBar {{ background: {c['surface']}; border-top: 1px solid {c['border']}; color: {c['text']}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {c['text']}; padding: 0 6px; }}
QFrame#vsep {{ background: {c['border']}; }}
QMenuBar {{ background: {c['surface']}; border-bottom: 1px solid {c['border']}; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {c['surface_alt']}; }}
QMenu {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 14px; border-radius: 3px; }}
QMenu::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 6px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QCheckBox, QRadioButton {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {c['border_strong']}; border-radius: 3px;
    background: {c['surface']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: url("{self.check_path}"); }}
QCheckBox::indicator:disabled {{ background: {c['surface_alt']}; border-color: {c['border']}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {c['border_strong']}; border-radius: 8px;
    background: {c['surface']}; }}
QRadioButton::indicator:checked {{ border: 4px solid {c['accent']}; width: 8px; height: 8px; }}
"""


# ---------------------------------------------------------------------------
# Icons
# ---------------------------------------------------------------------------
def icon(kind: str, color: str, size: int = 16) -> QIcon:
    sc = 3
    pm = QPixmap(size * sc, size * sc)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(sc, sc)
    col = QColor(color)
    s = float(size)
    pen = QPen(col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)

    def poly(points, fill=True):
        path = QPainterPath(QPointF(points[0][0] * s, points[0][1] * s))
        for x, y in points[1:]:
            path.lineTo(x * s, y * s)
        if fill:
            path.closeSubpath()
            p.fillPath(path, col)
        else:
            p.drawPath(path)

    if kind == "trace":
        p.drawRoundedRect(QRectF(s*.07, s*.14, s*.86, s*.72), 2, 2)
        poly([(.13,.53),(.32,.53),(.42,.32),(.55,.69),(.65,.49),(.87,.49)], fill=False)
    elif kind == "datafile":
        poly([(.23,.09),(.62,.09),(.82,.29),(.82,.91),(.23,.91),(.23,.09)], fill=False)
        poly([(.60,.09),(.60,.31),(.82,.31)], fill=False)
        for y in (.51,.68):
            poly([(.37,y),(.68,y)], fill=False)
    elif kind == "play":
        poly([(0.28, 0.18), (0.82, 0.5), (0.28, 0.82)])
    elif kind == "pause":
        p.fillRect(QRectF(s * 0.27, s * 0.2, s * 0.16, s * 0.6), col)
        p.fillRect(QRectF(s * 0.57, s * 0.2, s * 0.16, s * 0.6), col)
    elif kind == "record":
        p.setBrush(col); p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(s * 0.2, s * 0.2, s * 0.6, s * 0.6))
    elif kind == "stop":
        p.setBrush(col); p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(s * 0.22, s * 0.22, s * 0.56, s * 0.56), 1.5, 1.5)
    elif kind == "bolt":
        poly([(0.58, 0.08), (0.26, 0.56), (0.48, 0.56), (0.4, 0.92), (0.74, 0.42), (0.52, 0.42)])
    elif kind == "wave":
        poly([(0.06, 0.55), (0.3, 0.55), (0.4, 0.2), (0.55, 0.85), (0.66, 0.45), (0.94, 0.45)], fill=False)
    elif kind == "home":
        poly([(0.15, 0.5), (0.5, 0.18), (0.85, 0.5)], fill=False)
        poly([(0.25, 0.44), (0.25, 0.85), (0.75, 0.85), (0.75, 0.44)], fill=False)
    elif kind == "chip":
        p.drawRoundedRect(QRectF(s * 0.28, s * 0.28, s * 0.44, s * 0.44), 1.5, 1.5)
        for t in (0.38, 0.5, 0.62):
            for a, b in (((t, 0.12), (t, 0.28)), ((t, 0.72), (t, 0.88)), ((0.12, t), (0.28, t)), ((0.72, t), (0.88, t))):
                p.drawLine(QPointF(a[0] * s, a[1] * s), QPointF(b[0] * s, b[1] * s))
    elif kind == "db":
        for y in (0.22, 0.5, 0.78):
            p.drawEllipse(QRectF(s * 0.2, s * (y - 0.09), s * 0.6, s * 0.18))
        p.drawLine(QPointF(s * 0.2, s * 0.22), QPointF(s * 0.2, s * 0.78))
        p.drawLine(QPointF(s * 0.8, s * 0.22), QPointF(s * 0.8, s * 0.78))
    elif kind == "gear":
        cog = QPainterPath()
        for tooth in range(8):
            for angle, radius in ((-22.5, 0.32), (-13, 0.32), (-9, 0.44), (9, 0.44), (13, 0.32)):
                a = math.radians(45 * tooth + angle)
                point = QPointF(s * (0.5 + radius * math.cos(a)), s * (0.5 + radius * math.sin(a)))
                if cog.elementCount():
                    cog.lineTo(point)
                else:
                    cog.moveTo(point)
        cog.closeSubpath()
        cog.addEllipse(QRectF(s * 0.34, s * 0.34, s * 0.32, s * 0.32))
        cog.setFillRule(Qt.OddEvenFill)
        p.fillPath(cog, col)
    elif kind == "zoom_in" or kind == "zoom_out":
        p.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.5, s * 0.5))
        p.drawLine(QPointF(s * 0.56, s * 0.56), QPointF(s * 0.86, s * 0.86))
        p.drawLine(QPointF(s * 0.27, s * 0.39), QPointF(s * 0.51, s * 0.39))
        if kind == "zoom_in":
            p.drawLine(QPointF(s * 0.39, s * 0.27), QPointF(s * 0.39, s * 0.51))
    elif kind == "fit":
        for (x, y, dx, dy) in ((0.15, 0.15, 1, 1), (0.85, 0.15, -1, 1), (0.15, 0.85, 1, -1), (0.85, 0.85, -1, -1)):
            p.drawLine(QPointF(x * s, y * s), QPointF((x + 0.22 * dx) * s, y * s))
            p.drawLine(QPointF(x * s, y * s), QPointF(x * s, (y + 0.22 * dy) * s))
    elif kind == "pan":
        p.drawLine(QPointF(s * 0.5, s * 0.1), QPointF(s * 0.5, s * 0.9))
        p.drawLine(QPointF(s * 0.1, s * 0.5), QPointF(s * 0.9, s * 0.5))
        for a, b, c2 in (((0.5, 0.1), (0.4, 0.22), (0.6, 0.22)), ((0.5, 0.9), (0.4, 0.78), (0.6, 0.78)),
                         ((0.1, 0.5), (0.22, 0.4), (0.22, 0.6)), ((0.9, 0.5), (0.78, 0.4), (0.78, 0.6))):
            poly([a, b, c2])
    elif kind == "cursor":
        p.drawLine(QPointF(s * 0.35, s * 0.1), QPointF(s * 0.35, s * 0.9))
        p.drawLine(QPointF(s * 0.65, s * 0.1), QPointF(s * 0.65, s * 0.9))
    elif kind == "menu":
        for y in (0.25, 0.5, 0.75):
            poly([(0.16, y), (0.84, y)], fill=False)
    elif kind == "folder":
        poly([(0.1, 0.28), (0.4, 0.28), (0.48, 0.38), (0.9, 0.38), (0.9, 0.8), (0.1, 0.8), (0.1, 0.28)], fill=False)
    elif kind == "camera":
        p.drawRoundedRect(QRectF(s * 0.1, s * 0.3, s * 0.8, s * 0.52), 2, 2)
        p.drawEllipse(QRectF(s * 0.36, s * 0.4, s * 0.28, s * 0.28))
        p.drawLine(QPointF(s * 0.35, s * 0.3), QPointF(s * 0.42, s * 0.18))
        p.drawLine(QPointF(s * 0.42, s * 0.18), QPointF(s * 0.58, s * 0.18))
        p.drawLine(QPointF(s * 0.58, s * 0.18), QPointF(s * 0.65, s * 0.3))
    elif kind == "popout":
        poly([(0.55, 0.15), (0.85, 0.15), (0.85, 0.45)], fill=False)
        p.drawLine(QPointF(s * 0.85, s * 0.15), QPointF(s * 0.48, s * 0.52))
        poly([(0.42, 0.2), (0.15, 0.2), (0.15, 0.85), (0.8, 0.85), (0.8, 0.58)], fill=False)
    elif kind == "pencil":
        poly([(0.2, 0.8), (0.24, 0.62), (0.68, 0.18), (0.82, 0.32), (0.38, 0.76), (0.2, 0.8)], fill=False)
    elif kind == "plus" or kind == "minus":
        p.drawLine(QPointF(s * 0.22, s * 0.5), QPointF(s * 0.78, s * 0.5))
        if kind == "plus":
            p.drawLine(QPointF(s * 0.5, s * 0.22), QPointF(s * 0.5, s * 0.78))
    elif kind == "paste":
        p.drawRoundedRect(QRectF(s*.20, s*.19, s*.60, s*.70), 1.5, 1.5)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(s*.37, s*.10, s*.26, s*.16), 1, 1)
    elif kind == "repeat":
        p.drawArc(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64), 40 * 16, 280 * 16)
        poly([(0.78, 0.12), (0.84, 0.4), (0.58, 0.34)])
    elif kind == "prev":
        poly([(0.7, 0.2), (0.3, 0.5), (0.7, 0.8)])
    elif kind == "next":
        poly([(0.3, 0.2), (0.7, 0.5), (0.3, 0.8)])
    elif kind == "zero":
        p.drawLine(QPointF(s * 0.08, s * 0.5), QPointF(s * 0.92, s * 0.5))
        poly([(0.12, 0.25), (0.3, 0.25), (0.42, 0.75), (0.58, 0.25), (0.7, 0.75), (0.88, 0.75)], fill=False)
    elif kind == "dot":
        p.setBrush(col); p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(s * 0.3, s * 0.3, s * 0.4, s * 0.4))
    elif kind == "check":
        poly([(0.2, 0.52), (0.42, 0.74), (0.82, 0.28)], fill=False)
    elif kind in ("up", "down"):
        tip, tail = (.24, .78) if kind == "up" else (.76, .22)
        wing = tip + (.26 if kind == "up" else -.26)
        poly([(.5, tail), (.5, tip)], fill=False)
        poly([(.26, wing), (.5, tip), (.74, wing)], fill=False)
    elif kind == "copy":
        p.drawRoundedRect(QRectF(s * .34, s * .34, s * .50, s * .52), 1.5, 1.5)
        poly([(.24, .66), (.16, .66), (.16, .14), (.66, .14), (.66, .24)], fill=False)
    elif kind == "trash":
        poly([(.16, .28), (.84, .28)], fill=False)
        poly([(.38, .28), (.40, .14), (.60, .14), (.62, .28)], fill=False)
        poly([(.25, .28), (.30, .88), (.70, .88), (.75, .28)], fill=False)
        poly([(.42, .44), (.43, .72)], fill=False)
        poly([(.58, .44), (.57, .72)], fill=False)
    p.end()
    pm.setDevicePixelRatio(sc)
    return QIcon(pm)


def shape_icon(shape: str, color: str, w: int = 44, h: int = 22) -> QPixmap:
    """Small pulse/ramp glyph for the EP Step panel."""
    sc = 3
    pm = QPixmap(w * sc, h * sc)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(sc, sc)
    p.setPen(QPen(QColor(color), 1.6))
    if shape == "step":
        pts = [(2, h - 4), (12, h - 4), (12, 13), (22, 13), (22, 8), (32, 8), (32, 3), (w - 2, 3)]
    elif shape == "ramp":
        pts = [(2, h - 4), (12, h - 4), (32, 4), (32, h - 4), (w - 2, h - 4)]
    else:
        pts = [(2, h - 4), (12, h - 4), (12, 4), (32, 4), (32, h - 4), (w - 2, h - 4)]
    path = QPainterPath(QPointF(*pts[0]))
    for x, y in pts[1:]:
        path.lineTo(x, y)
    p.drawPath(path)
    p.end()
    pm.setDevicePixelRatio(sc)
    return pm
