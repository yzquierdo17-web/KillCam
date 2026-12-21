"""Killcam visual theme."""
from PySide6.QtGui import QColor

ACCENT = "#FF4655"
ACCENT2 = "#FF7A59"
BG0 = "#0B0C10"      # window
BG1 = "#14151B"      # panels
BG2 = "#1C1E26"      # inputs / cards
BG3 = "#252833"      # hover
LINE = "#262934"
TEXT = "#ECEDF2"
MUTED = "#8B8E9C"
GOLD = "#FFC84A"

C = {k: QColor(v) for k, v in dict(accent=ACCENT, bg0=BG0, bg1=BG1, bg2=BG2, bg3=BG3, line=LINE, text=TEXT,
                                   muted=MUTED, video="#4263EB", audio="#20A27A", text_trk="#E8590C",
                                   music="#7950F2", overlay="#1098AD", caption="#E67700", gold=GOLD,
                                   playhead=ACCENT).items()}

STYLE = f"""
* {{ font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Inter', sans-serif; font-size: 9.5pt; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG0}; }}
QWidget#panel {{ background: {BG1}; border: 1px solid {LINE}; border-radius: 12px; }}
QWidget#card {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 10px; }}
QWidget#rail {{ background: {BG0}; }}
QWidget#topbar {{ background: {BG0}; }}
QLabel#h1 {{ font-size: 12pt; font-weight: 700; }}
QLabel#h2 {{ font-size: 10pt; font-weight: 700; }}
QLabel#section {{ color: {MUTED}; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#badge {{ background: rgba(255,70,85,0.14); color: {ACCENT}; border-radius: 8px; padding: 2px 8px; font-size: 8pt; font-weight: 700; }}
QLabel#timecode {{ font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 12.5pt; color: white; }}
QToolButton, QPushButton {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 7px; padding: 6px 12px; }}
QToolButton:hover, QPushButton:hover {{ background: {BG3}; border-color: #383C4A; }}
QToolButton:checked, QPushButton:checked {{ background: rgba(255,70,85,0.16); border-color: {ACCENT}; color: white; }}
QPushButton:disabled, QToolButton:disabled {{ color: #5A5D6A; }}
QPushButton#accent {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {ACCENT}, stop:1 {ACCENT2});
  border: none; color: white; font-weight: 700; padding: 8px 18px; }}
QPushButton#accent:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF5E6B, stop:1 #FF8F72); }}
QPushButton#accent:disabled {{ background: {BG3}; color: {MUTED}; }}
QPushButton#ghost, QToolButton#ghost {{ background: transparent; border: none; border-radius: 7px; padding: 6px; }}
QPushButton#ghost:hover, QToolButton#ghost:hover {{ background: {BG2}; }}
QToolButton#ghost:checked {{ background: rgba(255,70,85,0.16); }}
QToolButton#rail {{ background: transparent; border: none; border-radius: 10px; padding: 8px 2px; color: {MUTED};
  font-size: 7.5pt; font-weight: 600; }}
QToolButton#rail:hover {{ background: {BG2}; color: {TEXT}; }}
QToolButton#rail:checked {{ background: {BG2}; color: white; }}
QPushButton#chip {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 14px; padding: 5px 12px; font-size: 8.5pt; }}
QPushButton#chip:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 700; }}
QPushButton#chip:hover {{ border-color: #444857; }}
QPushButton#play {{ background: white; border: none; border-radius: 20px; min-width: 40px; max-width: 40px;
  min-height: 40px; max-height: 40px; padding: 0; }}
QPushButton#play:hover {{ background: #E6E6EA; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 11px; border: none;
  border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: 8px; padding: 6px; margin: 2px; }}
QListWidget::item:hover {{ background: {BG2}; }}
QListWidget::item:selected {{ background: rgba(255,70,85,0.14); border: 1px solid {ACCENT}; }}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: {BG2}; border: 1px solid {LINE};
  border-radius: 7px; padding: 5px 8px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {BG2}; border: 1px solid {LINE}; selection-background-color: {ACCENT}; outline: none; }}
QTextBrowser {{ background: transparent; border: none; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QSlider::handle:horizontal:hover {{ background: {ACCENT}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #3A3D4A; background: {BG2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 7px; border: 1px solid #3A3D4A; background: {BG2}; }}
QRadioButton::indicator:checked {{ background: {ACCENT}; border: 3px solid {BG2}; }}
QProgressBar {{ border: none; border-radius: 3px; background: {BG3}; max-height: 6px; text-align: center; font-size: 1px; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {ACCENT}, stop:1 {ACCENT2}); border-radius: 3px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; border: none; }}
QScrollBar::handle:horizontal {{ background: #343846; border-radius: 5px; min-width: 30px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #343846; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ width: 0; height: 0; background: none; }}
QScrollArea, QScrollArea > QWidget > QWidget, QTabWidget > QStackedWidget > QWidget, QStackedWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: {BG0}; }}
QSplitter::handle:hover {{ background: rgba(255,70,85,0.35); }}
QStatusBar {{ background: {BG0}; color: {MUTED}; }}
QMenuBar {{ background: {BG0}; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: 4px; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {ACCENT}; }}
QMenu {{ background: {BG1}; border: 1px solid {LINE}; padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QToolTip {{ background: {BG2}; border: 1px solid {LINE}; color: {TEXT}; padding: 5px 8px; border-radius: 6px; }}
"""


def fmt_tc(t: float, fps: int = 60) -> str:
    t = max(0.0, t)
    h = int(t // 3600); m = int(t % 3600 // 60); s = int(t % 60); f = int((t % 1) * fps)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def fmt_short(t: float) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"
