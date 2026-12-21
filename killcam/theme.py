"""Killcam visual theme."""
from PySide6.QtGui import QColor

ACCENT = "#FF4655"
BG0 = "#0E0F13"      # window
BG1 = "#16171D"      # panels
BG2 = "#1E2028"      # inputs / cards
LINE = "#2A2D38"
TEXT = "#E8E9EF"
MUTED = "#8A8D9A"

C = {k: QColor(v) for k, v in dict(accent=ACCENT, bg0=BG0, bg1=BG1, bg2=BG2, line=LINE, text=TEXT,
                                   muted=MUTED, video="#3B5BDB", audio="#2F9E6E", text_trk="#C2410C",
                                   music="#7048E8", playhead=ACCENT).items()}

STYLE = f"""
* {{ font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Inter', sans-serif; font-size: 9.5pt; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG0}; }}
QWidget#panel {{ background: {BG1}; border: 1px solid {LINE}; border-radius: 10px; }}
QLabel#h1 {{ font-size: 11pt; font-weight: 600; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#timecode {{ font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 12pt; color: white; }}
QToolBar {{ background: {BG0}; border: none; padding: 6px; spacing: 4px; }}
QToolBar QToolButton {{ padding: 6px 10px; border-radius: 6px; }}
QToolBar QToolButton:hover {{ background: {BG2}; }}
QToolButton, QPushButton {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 6px; padding: 6px 12px; }}
QToolButton:hover, QPushButton:hover {{ background: #272A35; border-color: #3A3E4C; }}
QToolButton:checked {{ background: {ACCENT}33; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {MUTED}; }}
QPushButton#accent {{ background: {ACCENT}; border: none; color: white; font-weight: 600; padding: 7px 18px; }}
QPushButton#accent:hover {{ background: #FF5E6B; }}
QPushButton#flat {{ background: transparent; border: none; }}
QPushButton#flat:hover {{ background: {BG2}; }}
QPushButton#transport {{ background: transparent; border: none; font-size: 13pt; padding: 4px 8px; }}
QPushButton#transport:hover {{ background: {BG2}; }}
QPushButton#play {{ background: white; color: black; border: none; border-radius: 18px; font-size: 13pt;
  min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; border: none;
  border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: 8px; padding: 6px; margin: 2px; }}
QListWidget::item:hover {{ background: {BG2}; }}
QListWidget::item:selected {{ background: {ACCENT}26; border: 1px solid {ACCENT}; }}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit {{ background: {BG2}; border: 1px solid {LINE};
  border-radius: 6px; padding: 5px 8px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {BG2}; border: 1px solid {LINE}; selection-background-color: {ACCENT}; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {LINE}; background: {BG2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QProgressBar {{ border: none; border-radius: 4px; background: {BG2}; height: 8px; text-align: center; font-size: 8pt; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QScrollBar:horizontal {{ background: {BG1}; height: 10px; border: none; }}
QScrollBar::handle:horizontal {{ background: #3A3E4C; border-radius: 5px; min-width: 30px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #3A3E4C; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSplitter::handle {{ background: {BG0}; }}
QStatusBar {{ background: {BG0}; color: {MUTED}; }}
QMenuBar {{ background: {BG0}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {ACCENT}; }}
QMenu {{ background: {BG1}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QToolTip {{ background: {BG2}; border: 1px solid {LINE}; color: {TEXT}; padding: 4px; }}
QScrollArea, QScrollArea > QWidget > QWidget, QTabWidget > QStackedWidget > QWidget {{ background: transparent; }}
QGroupBox {{ border: none; margin-top: 18px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 0; color: {MUTED}; font-size: 8.5pt; }}
"""


def fmt_tc(t: float, fps: int = 60) -> str:
    """HH:MM:SS:FF timecode."""
    t = max(0.0, t)
    h = int(t // 3600); m = int(t % 3600 // 60); s = int(t % 60); f = int((t % 1) * fps)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def fmt_short(t: float) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"
