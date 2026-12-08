"""Calm, accessible greys following the current Qt application palette."""

from qgis.PyQt.QtGui import QColor, QPalette, QTextOption
from qgis.PyQt.QtCore import Qt, QSize
from qgis.PyQt.QtWidgets import QApplication, QPlainTextEdit, QScrollArea, QFrame, QTextEdit


class RequestEdit(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setObjectName("GroundSurfRequest")
        self.setMinimumHeight(105)
        self.setMaximumHeight(240)
        self.setPlaceholderText(
            "Describe what you need in your own words…\n\n"
            "For example: Find boreholes, terrain and aerial imagery in this area."
        )

    def sizeHint(self):
        return QSize(320, 180)

    def text(self):
        return self.toPlainText()


def wrap_results(widget):
    """Keep even long URLs and local paths readable within a narrow results pane."""
    widget.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
    widget.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def scroll_page(widget):
    """Keep page minimum sizes from expanding the surrounding QGIS dock."""
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(widget)
    return scroll


def colours(dark):
    return (
        ("#252525", "#2d2d2d", "#e0e0de", "#a9a9a7", "#525252", "#414141", "#555555")
        if dark
        else ("#e6e6e3", "#efefec", "#383838", "#666664", "#bcbcb8", "#d5d5d1", "#c7c7c3")
    )


def text_palette(widget):
    dark = QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
    _, field, fg, muted, _, _, _ = colours(dark)
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor(field))
    palette.setColor(QPalette.ColorRole.Text, QColor(fg))
    if hasattr(QPalette.ColorRole, "PlaceholderText"):
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(muted))
    widget.setPalette(palette)


def stylesheet(dark=None):
    if dark is None:
        dark = QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
    bg, field, fg, muted, border, button, hover = colours(dark)
    return f"""
    QWidget {{ background-color: {bg}; color: {fg}; }}
    QLabel, QCheckBox {{ color: {fg}; background: transparent; }}
    QPlainTextEdit, QTextEdit, QTextBrowser, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
        background: {field}; color: {fg}; border: 1px solid {border}; border-radius: 5px;
        padding: 6px; selection-background-color: {hover}; selection-color: {fg};
    }}
    QPlainTextEdit#GroundSurfRequest {{ padding: 10px; }}
    QPushButton {{ background: {button}; color: {fg}; border: 1px solid {border};
        border-radius: 5px; padding: 7px; }}
    QPushButton:hover, QPushButton:checked {{ background: {hover}; }}
    QPushButton:disabled {{ color: {muted}; background: {bg}; }}
    QPushButton#GroundSurfPrimary {{ font-weight: 600; padding: 10px; background: {hover}; }}
    QPushButton#GroundSurfPrimary:disabled {{ color: {muted}; background: {bg}; }}
    QTabWidget::pane {{ border: 0; background: {bg}; }}
    QComboBox QAbstractItemView {{ background: {field}; color: {fg}; selection-background-color: {hover}; }}
    """
