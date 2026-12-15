"""A small dark stylesheet, in the spirit of the firmware dashboard."""

ACCENT = "#5ad1c4"
BG = "#14171a"
PANEL = "#1b1f24"
INK = "#e7edf2"
MUTED = "#8a97a3"

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {INK}; font-size: 14px; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid #272c33; border-radius: 10px; }}
QLabel#title {{ font-size: 22px; font-weight: 700; }}
QLabel#muted {{ color: {MUTED}; }}
QLineEdit, QComboBox {{
  background: {BG}; border: 1px solid #2c333b; border-radius: 8px; padding: 8px 10px;
}}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QPushButton {{
  background: {ACCENT}; color: #06201d; border: none; border-radius: 8px;
  padding: 9px 16px; font-weight: 600;
}}
QPushButton:disabled {{ background: #2c333b; color: {MUTED}; }}
QPushButton#ghost {{ background: transparent; color: {MUTED}; border: 1px solid #2c333b; }}
QPlainTextEdit {{
  background: #0f1216; border: 1px solid #272c33; border-radius: 8px;
  font-family: "DejaVu Sans Mono", monospace; font-size: 12px; color: #b9c6d1;
}}
QCheckBox {{ color: {MUTED}; }}
"""
