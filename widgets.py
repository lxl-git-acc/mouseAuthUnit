"""Visual components for the Windows macro editor."""

from __future__ import annotations

from functools import lru_cache
import re

from PySide6.QtCore import QByteArray, QRect, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QIcon, QPainter, QPixmap, QSyntaxHighlighter, QTextCharFormat,
    QTextCursor, QTextFormat,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSpinBox, QTextEdit,
    QVBoxLayout, QWidget,
)

from profiles import MODES


def palette(dark: bool) -> dict[str, str]:
    light = ("#ffffff", "#f6f8fc", "#fafbfe", "#18233a", "#465573", "#62708a",
             "#dce2ec", "#2956d5", "#e7efff", "#bd3042", "#fff1f2", "#087955",
             "#e4f8f1", "#95540e", "#fff1d8", "#7e49c8", "#047c78")
    night = ("#1c2230", "#171d29", "#151b27", "#f0f3fb", "#d0d8e9", "#a1afc7",
             "#364054", "#98b9ff", "#283b60", "#ff94a2", "#422435", "#5be4b8",
             "#153c38", "#ffbe67", "#463826", "#c7a0ff", "#65dfcd")
    return dict(zip(
        "paper side well ink text muted line blue tint red rose green mint amber cream purple teal".split(),
        night if dark else light,
    ))


_ICONS = {
    "mouse": '<rect x="5" y="2" width="14" height="20" rx="7"/><path d="M12 7v3"/>',
    "click": '<path d="M9 9l12 5-5 2-2 5L9 9ZM17 17l4 4M7 2v3M2 7h3M3 3l2 2M11 5l2-2M3 13l2-2"/>',
    "key": '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8"/>',
    "text": '<path d="M4 7V4h16v3M12 4v16M8 20h8"/>',
    "orb": '<circle cx="15" cy="15" r="6.7"/><path d="M3 3l5 5M3 9h6V3M12 14a3 3 0 0 1 3-2"/>',
    "minus": '<path d="M5 12h14"/>',
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "book": '<path d="M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14"/>',
    "undo": '<path d="M9 5 4 10l5 5M4 10h11a5 5 0 0 1 0 10h-4"/>',
    "redo": '<path d="m15 5 5 5-5 5m5-5H9a5 5 0 0 0 0 10h4"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4h.01"/>',
    "pause": '<circle cx="12" cy="12" r="9"/><path d="M9 9v6m6-6v6"/>',
    "hold": '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M12 7v7m-3-3 3 3 3-3M9 17h6"/>',
    "repeat": '<path d="M19 9a8 8 0 1 0 0 6M19 4v5h-5m-4 0 4 3-4 3z"/>',
    "close": '<path d="M5 5l14 14M5 19L19 5"/>',
    "plus": '<path d="M4 12h16M12 4v16"/>',
    "copy": '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M15 5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2"/>',
    "edit": '<path d="M3 21l5-1L21 7q1-1-1-3t-3-1L4 16l-1 5ZM14 6l4 4"/>',
    "time": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "loop": '<path d="M3 11V9a4 4 0 0 1 4-4h13l-3-3M20 5l-3 3M21 13v2a4 4 0 0 1-4 4H4l3 3M4 19l3-3"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 5 2.3q-2 1.4-2 2.7M12 17h.1"/>',
    "save": '<path d="M5 3h12l4 4v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM7 3v6h9V3M7 21v-8h10v8"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/>',
    "play": '<path d="M6 4q0-2 2-1l13 8q1 1 0 2L8 21q-2 1-2-1Z" fill="currentColor"/>',
    "trash": '<path d="M3 6h18M9 6V3h6v3M5 6l1 14q0 1 2 1h8q2 0 2-1l1-14M10 10v7M14 10v7"/>',
    "settings": '<path d="M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10"/><circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="9" cy="18" r="2"/>',
    "check": '<path d="M4 12l5 5L20 6"/>',
}


@lru_cache(maxsize=160)
def icon(name: str, color: str, size: int = 18) -> QIcon:
    bg = ""
    if name == "logo":
        bg = ('<defs><linearGradient id="a" x2="0.7" y2="1"><stop stop-color="#6ea3ff"/>'
              '<stop offset="1" stop-color="#2547dd"/></linearGradient></defs>'
              '<rect width="24" height="24" rx="6" fill="url(#a)" stroke="none"/>')
        path = '<g transform="translate(4 4) scale(.67)" stroke-width="2.2">' + _ICONS["mouse"] + '</g>'
    else:
        path = _ICONS[name]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="{color}" '
           f'fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8">'
           f'{bg}{path.replace("currentColor", color)}</svg>')
    image = QPixmap(2 * size, 2 * size)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    image.setDevicePixelRatio(2)
    return QIcon(image)


def row(widget=None, margins=(0, 0, 0, 0), gap=8) -> QHBoxLayout:
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def column(widget=None, margins=(0, 0, 0, 0), gap=8) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def label(text="", role="") -> QLabel:
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setObjectName(role)
    return result


def button(text, action, role="", glyph="", tip="") -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName(role)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setAutoDefault(False)
    btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    btn.setIconSize(QSize(17, 17))
    if glyph:
        btn.setProperty("glyph", glyph)
    if tip:
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
    if action:
        btn.clicked.connect(action)
    if not text and role in ("flat", "exit"):
        btn.setFixedSize(32, 32)
    return btn


def refresh_icons(parent, colors):
    for btn in parent.findChildren(QPushButton):
        glyph = btn.property("glyph")
        if glyph:
            tone = {"primary": "#ffffff", "float": colors["blue"], "panic": colors["red"],
                    "flat": colors["muted"], "referenceToggle": colors["blue"],
                    "exit": colors["muted"]}.get(btn.objectName(), colors["text"])
            btn.setIcon(icon(glyph, tone))


def styles(c: dict[str, str]) -> str:
    return """
        QWidget {color:%(ink)s; font-family:'Microsoft YaHei UI'; font-size:14px;}
        #shell,QDialog,QMessageBox,QInputDialog,QToolTip {background:%(paper)s;}
        #shell {border:1px solid %(line)s; border-radius:13px;}
        QToolTip {padding:6px; color:%(ink)s; border:1px solid %(line)s;}
        #sidebar {background:%(side)s; border-right:1px solid %(line)s;}
        #header {background:transparent; border:0; border-bottom:1px solid %(line)s;}
        #footer {background:transparent; border:0; border-top:1px solid %(line)s;}
        #divider {background:%(line)s;}
        QLabel {background:transparent; border:none;}
        #brand {font-size:16px; font-weight:650;}
        #title {font-size:22px; font-weight:650;}
        #sectionTitle {font-size:14px;font-weight:600;color:%(ink)s;}
        #itemCount {color:%(muted)s;font-size:12px;padding:1px 5px;}
        #label {font-size:13px; color:%(text)s; font-weight:600;}
        #muted {font-size:12px; color:%(muted)s;}
        #note {font-size:13px; color:%(muted)s;}
        #validation {font-size:13px; color:%(red)s; background:%(rose)s; border-radius:6px; padding:8px;}
        QPushButton,QLineEdit,QSpinBox,QComboBox {
            border:1px solid %(line)s; border-radius:8px; background:%(paper)s;
            color:%(text)s; padding:8px 13px; min-height:20px;
        }
        QPushButton:hover {background:%(tint)s; color:%(blue)s; border-color:%(blue)s;}
        QPushButton:pressed {background:%(side)s;}
        QPushButton#primary {background:#345ee8;color:white;border-color:#345ee8;font-weight:600;padding:9px 18px;}
        QPushButton#primary:hover {background:#284ed6;}
        QPushButton#primary:pressed {background:#1d3fb9;}
        QPushButton#primary:disabled {background:%(side)s;color:%(muted)s;border-color:%(line)s;}
        QPushButton#panic {color:%(red)s;border:1px solid %(red)s;}
        QPushButton#panic:hover {background:%(rose)s;}
        QPushButton#float {background:%(tint)s;color:%(blue)s;border:1px solid transparent;font-size:13px;padding:5px 12px;}
        QPushButton#float:hover {border-color:%(blue)s;}
        QPushButton#flat,QPushButton#exit,QPushButton#hint {
            color:%(muted)s; background:transparent; border:1px solid transparent; padding:2px; font-size:13px;
        }
        QPushButton#flat:hover,QPushButton#hint:hover {background:%(tint)s;color:%(blue)s;}
        QPushButton#exit:hover {background:%(rose)s;color:%(red)s;}
        QPushButton#referenceToggle,QPushButton#tool {
            background:transparent;border:1px solid transparent;padding:3px 7px;
            color:%(blue)s;font-size:13px;border-radius:6px;
        }
        QPushButton#tool {color:%(text)s;}
        QPushButton#tool:hover,QPushButton#referenceToggle:hover,QPushButton#referenceToggle:checked {
            background:%(tint)s;color:%(blue)s;
        }
        QPushButton#tool:disabled {color:%(muted)s;}
        QPushButton#binding {text-align:left;color:%(ink)s;}
        QPushButton#binding:disabled,QComboBox:disabled,QSpinBox:disabled {
            color:%(muted)s;background:%(side)s;
        }
        QPushButton#profile {padding:0; border:0;min-height:60px;}
        QPushButton:disabled {color:%(muted)s; background:transparent;}
        QLineEdit,QSpinBox,QComboBox {color:%(ink)s; selection-background-color:#355fec;selection-color:white;}
        QComboBox::drop-down {border:none;width:28px;}
        QLineEdit:focus,QSpinBox:focus,QComboBox:focus,QPushButton:focus {border:1px solid %(blue)s;}
        QComboBox QAbstractItemView {background:%(paper)s;color:%(ink)s;selection-background-color:%(tint)s;selection-color:%(blue)s;}
        QScrollArea,QScrollArea>QWidget>QWidget {background:transparent;border:0;}
        QScrollBar:vertical {background:transparent; width:8px; margin:0;}
        QScrollBar::handle:vertical {background:%(line)s; min-height:28px; border-radius:4px;}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:none;}
        QFrame#editor {background:%(well)s; border:1px solid %(line)s; border-radius:9px;}
        QFrame#editor[active="true"] {border-color:%(blue)s;}
        QFrame#reference {background:%(side)s;border:1px solid %(line)s;border-radius:9px;}
        QPushButton#section {font-size:12px;border:1px solid transparent;border-radius:5px;
            padding:3px 4px;background:transparent;color:%(muted)s;}
        QPushButton#section:hover {color:%(blue)s;}
        QPushButton#section:checked {background:%(paper)s;color:%(blue)s;border-color:%(line)s;font-weight:600;}
        QPushButton#snippet {background:transparent;border:1px solid transparent;min-height:23px;padding:0;}
        QPushButton#snippet:hover,QPushButton#snippet:focus {background:%(tint)s;border-color:%(line)s;}
        QPushButton#snippet:pressed {border-color:%(blue)s;}
        QLabel#refName {font-size:12px;color:%(text)s;}
        QLabel#refCode {font:13px 'Consolas';color:%(blue)s;}
        QLabel#refCode:disabled,QLabel#refName:disabled,QPushButton#mouseKey:disabled {color:%(muted)s;}
        QLabel#refNote {padding:3px 7px;color:%(muted)s;font-size:12px;}
        QLabel#refDetail {font-size:12px;color:%(muted)s;padding-bottom:6px;}
        QPushButton#mouseKey {color:%(blue)s;font-size:12px;border-radius:5px;padding:2px 6px;}
        QPushButton#mouseKey:hover {border-color:%(blue)s;background:%(tint)s;}
        QFrame#codefoot {border-top:1px solid %(line)s;}
        QPlainTextEdit {background:%(well)s;border:none;font:16px 'Consolas';selection-background-color:#355fec;selection-color:white;}
        QCheckBox {spacing:8px;}
        QCheckBox::indicator {width:16px;height:16px;border:1px solid %(muted)s;background:%(paper)s;border-radius:5px;}
        QCheckBox::indicator:checked {border:1px solid #355fec;background:#355fec;}
        QCheckBox::indicator:hover {border-color:%(blue)s;}
        QCheckBox::indicator:disabled {border-color:%(line)s;background:%(side)s;}
        QCheckBox::indicator:checked:disabled {background:%(muted)s;}
    """ % c


class CheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            p = QPainter(self)
            icon("check", "#ffffff", 16).paint(p, 1, (self.height()-16)//2, 16, 16)
            p.end()


class ChoiceBox(QComboBox):
    def wheelEvent(self, event):
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon("chevron", self.palette().text().color().name()).paint(
            painter, self.width() - 28, (self.height() - 16) // 2, 16, 16)
        painter.end()


class IntervalBox(QSpinBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class StatusText(QLabel):
    """Use available space after buttons resize, keeping full text on hover."""

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("note")

    def show_message(self, message):
        self.setToolTip(message)
        self.setAccessibleName(message)
        self._fit()

    def _fit(self):
        line = self.toolTip().replace("\n", "  ")
        self.setText(self.fontMetrics().elidedText(line, Qt.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class TitleBar(QFrame):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


class ProfileButton(QPushButton):
    """A two-column item that keeps its key legible at any sidebar width."""

    def __init__(self, profile, selected: bool, colors: dict[str, str]):
        super().__init__()
        self.setObjectName("profile")
        self.profile = profile
        self.name, self.key = profile.name, profile.hotkey or "未绑定"
        self.colors = colors
        self.selected = selected
        self.setFixedHeight(60)
        self.setMinimumWidth(0)
        self.setToolTip(f"{self.name}   ·   {self.key}")
        self.setAccessibleName(self.toolTip())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        tone = c["blue"] if self.selected else c["ink"]
        rect = self.rect().adjusted(1, 1, -1, -1)
        if self.selected or (self.isEnabled() and (self.underMouse() or self.hasFocus())):
            p.setBrush(QColor(c["tint"] if self.selected else c["paper"]))
            p.setPen(QColor(c["blue"]) if self.hasFocus() else Qt.NoPen)
            p.drawRoundedRect(rect, 9, 9)
        if self.selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["blue"]))
            p.drawRoundedRect(QRect(2, 17, 3, 26), 1.5, 1.5)
        mode = self.profile.mode
        glyph = {"toggle": "loop", "repeat": "repeat", "once": "play", "hold": "hold"}[mode]
        icon(glyph, tone).paint(p, 13, 20, 20, 20)
        font = self.font()
        font.setPixelSize(12)
        p.setFont(font)
        alignment = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        key_width = min(p.fontMetrics().horizontalAdvance(self.key) + 14, self.width()-116)
        key_rect = QRect(self.width()-key_width-10, 30, key_width, 21)
        if self.profile.hotkey:
            p.setBrush(QColor(c["paper"]))
            p.setPen(QColor(c["line"]))
            p.drawRoundedRect(key_rect, 4, 4)
        p.setPen(QColor(c["muted"]))
        p.drawText(QRect(43, 30, 60, 21), alignment, MODES[mode])
        p.setPen(QColor(tone if self.profile.hotkey else c["muted"]))
        p.drawText(key_rect, Qt.AlignmentFlag.AlignCenter,
                   p.fontMetrics().elidedText(self.key, Qt.ElideMiddle, max(1, key_width-6)))
        text_rect = QRect(43, 7, self.width()-56, 22)
        p.setPen(QColor(tone))
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.DemiBold if self.selected else QFont.Weight.Normal)
        p.setFont(font)
        p.drawText(text_rect, alignment, p.fontMetrics().elidedText(
            self.name, Qt.TextElideMode.ElideRight, text_rect.width()))
        p.end()


class Syntax(QSyntaxHighlighter):
    def __init__(self, document, colors):
        self.colors = colors
        super().__init__(document)

    def highlightBlock(self, text):
        stripped = text.lstrip()
        if stripped.startswith("#"):
            self.setFormat(0, len(text)*2, QColor(self.colors["muted"]))
        else:
            match = re.match(r"\s*(hold|持续|wait|等待|mouse|text|文本)(?=\s*:)", text, re.I)
            if match:
                word = match.group(1).lower()
                role = "purple" if word in ("hold", "持续") else "teal" if word in ("wait", "等待") else "blue"
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(self.colors[role]))
                fmt.setFontWeight(QFont.Weight.DemiBold)
                self.setFormat(match.start(1), len(word), fmt)


def annotation(line: str) -> str:
    line = line.strip().lower()
    if not line or line.startswith("#"):
        return ""
    kind, _, value = line.partition(":")
    value = value.strip()
    if kind in ("hold", "持续"):
        return "持续按住 " + value.upper()
    if kind in ("wait", "等待"):
        return f"等待 {value} ms"
    if kind in ("text", "文本"):
        return "输入文本"
    return {"mouse:left": "单击左键", "mouse:middle": "单击中键",
            "mouse:right": "单击右键", "enter": "回车"}.get(line, "")


class Gutter(QWidget):
    def paintEvent(self, event):
        editor = self.parentWidget()
        p = QPainter(self)
        p.setPen(QColor(editor.colors["line"]))
        p.drawLine(self.width()-1, 3, self.width()-1, self.height()-4)
        p.setPen(QColor(editor.colors["muted"]))
        p.setFont(QFont("Consolas", 10))
        for block, y, height in editor.visible_lines():
            p.drawText(QRect(0, y, self.width()-2, height),
                       Qt.AlignmentFlag.AlignCenter, str(block.blockNumber()+1))
        p.end()


class ActionEditor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.colors = palette(False)
        self.syntax = Syntax(self.document(), self.colors)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabChangesFocus(True)
        self.setMinimumHeight(100)
        self.setMinimumWidth(120)
        self.document().setDocumentMargin(11)
        self.setPlaceholderText("每行一个动作，例如 mouse:left")
        self.setAccessibleName("动作序列")
        self.gutter = Gutter(self)
        self.setViewportMargins(42, 0, 0, 0)
        self.updateRequest.connect(lambda *_: self.gutter.update())
        self.cursorPositionChanged.connect(self._highlight)

    def insert_example(self, code: str, mapping: bool = False):
        """Insert whole lines without splitting an action or clearing undo history."""
        if self.isReadOnly():
            return
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if mapping:
            # Replace action lines only. Preserve notes and keep the new key selected.
            lines = self.toPlainText().split("\n")
            actions = [i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")]
            if not actions and lines[-1].strip():
                lines.append("")
            target = actions[0] if actions else len(lines) - 1
            for index in reversed(actions[1:]):
                del lines[index]
            lines[target] = code
            cursor.select(QTextCursor.Document)
            cursor.insertText("\n".join(lines))
            cursor.setPosition(self.document().findBlockByNumber(target).position())
            cursor.movePosition(QTextCursor.EndOfBlock)
        else:
            cursor.clearSelection()
            if cursor.block().text().strip():
                cursor.movePosition(QTextCursor.EndOfBlock)
                cursor.insertBlock()
            else:
                cursor.movePosition(QTextCursor.StartOfBlock)
                cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            cursor.insertText(code)
        cursor.endEditBlock()
        if not code.startswith("mouse:"):
            value = code.split(":", 1)[-1]
            cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(value))
        self.setTextCursor(cursor)
        self.setFocus()
        self.ensureCursorVisible()

    def _highlight(self):
        if not self.hasFocus() or self.isReadOnly():
            self.setExtraSelections([])
            return
        line = QTextEdit.ExtraSelection()
        line.cursor = self.textCursor()
        line.cursor.clearSelection()
        line.format.setProperty(QTextFormat.FullWidthSelection, True)
        line.format.setBackground(QColor(self.colors["tint"]))
        self.setExtraSelections([line])

    def _focus_changed(self):
        container = self.parentWidget()
        if container and container.objectName() == "editor":
            container.setProperty("active", self.hasFocus() and not self.isReadOnly())
            container.style().unpolish(container)
            container.style().polish(container)
            container.update()
        self._highlight()

    def setReadOnly(self, read_only):
        if self.isReadOnly() != read_only:
            super().setReadOnly(read_only)
            self._focus_changed()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._focus_changed()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._focus_changed()

    def set_colors(self, colors):
        self.colors = self.syntax.colors = colors
        self.syntax.rehighlight()
        self.gutter.update()
        self._highlight()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.gutter.setGeometry(0, 0, 42, self.viewport().height())

    def visible_lines(self):
        block = self.firstVisibleBlock()
        while block.isValid():
            y = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
            if y > self.viewport().height():
                break
            yield block, y, self.fontMetrics().height()
            block = block.next()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.horizontalScrollBar().value():
            return
        p = QPainter(self.viewport())
        p.setFont(QFont("Microsoft YaHei UI", 9))
        p.setPen(QColor(self.colors["muted"]))
        w = self.viewport().width()-16
        for block, y, h in self.visible_lines():
            note = annotation(block.text())
            if note and block.layout().lineCount():
                spare = w - block.layout().lineAt(0).naturalTextWidth() - 38
                if p.fontMetrics().horizontalAdvance(note) < spare:
                    p.drawText(QRect(0, y, w, h),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, note)
        p.end()
