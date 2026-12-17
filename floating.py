"""Non-activating desktop controls for the macro tool."""

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)


# Qt's Windows backend maps WindowDoesNotAcceptFocus to WS_EX_NOACTIVATE.
# Use it for both windows, including the expanded menu, so the macro's
# destination keeps keyboard focus while the user clicks a profile.
_FLAGS = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
_STATES = {
    # State label, ring on the navy disc, foreground on a light background
    "idle": ("已停止", "#b5c7e2", "#556884"),
    "starting": ("准备中", "#ffba57", "#955100"),
    "waiting": ("待松键", "#ffba57", "#955100"),
    "running": ("运行中", "#31e2ad", "#087951"),
    "stopping": ("停止中", "#ffba57", "#955100"),
    "switching": ("切换中", "#ffba57", "#955100"),
    "error": ("异常", "#ff8393", "#be3040"),
}


def _bounded(point: QPoint, area: QRect, widget: QWidget) -> QPoint:
    """Clamp a top-left coordinate to the usable area, including negative screens."""
    return QPoint(
        max(area.left(), min(point.x(), area.right() + 1 - widget.width())),
        max(area.top(), min(point.y(), area.bottom() + 1 - widget.height())),
    )


def draw_ball(painter: QPainter, size: int, minimal: bool, state: str, name: str, key: str):
    """Draw the overlay and settings preview in the same 68 px coordinate system."""
    label, ring, _ = _STATES[state]
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(size / 68, size / 68)
    if minimal:
        painter.setBrush(QColor(ring))
        painter.setPen(QPen(QColor("#111e36"), 4))
        painter.drawEllipse(QRect(19, 19, 30, 30))
        return

    background = QRadialGradient(23, 10, 53)
    background.setColorAt(0, QColor("#465672"))
    background.setColorAt(1, QColor("#111e36"))
    painter.setBrush(background)
    painter.setPen(QPen(QColor("#e0e9ff"), 2))
    painter.drawEllipse(QRect(1, 1, 66, 66))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(ring), 3))
    painter.drawEllipse(QRect(6, 6, 56, 56))
    # Below 52 px the ring conveys state so the key can stay legible.
    compact = size < 52
    font = QFont("Microsoft YaHei UI")
    font.setWeight(QFont.DemiBold)
    font.setPixelSize(21 if compact else 17)
    if key in {"Mouse4", "Mouse5"}:
        key = "M" + key[-1]
    if not key or QFontMetrics(font).horizontalAdvance(key) > 44:
        key = name[:2]
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(QRect(8, 19, 52, 30) if compact else QRect(8, 14, 52, 22), Qt.AlignCenter, key)
    if not compact:
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(ring))
        painter.drawText(QRect(8, 36, 52, 17), Qt.AlignCenter, label)


class _Details(QWidget):
    """The hover card doubles as the right-click menu."""

    entered = Signal()
    left = Signal()

    def __init__(self, parent):
        super().__init__(parent, _FLAGS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(286)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("floatingCard")
        outer.addWidget(card)
        column = QVBoxLayout(card)
        column.setContentsMargins(15, 13, 15, 14)
        column.setSpacing(10)
        self.name = QLabel()
        self.name.setObjectName("profileName")
        self.key = QLabel()
        self.key.setObjectName("hotkey")
        self.status = QLabel()
        self.clock = QLabel()
        self.clock.setObjectName("elapsed")
        self.note = QLabel()
        self.note.setObjectName("note")
        self.note.setWordWrap(True)
        self.note.setMaximumHeight(78)
        for label in (self.name, self.key, self.status, self.clock, self.note):
            label.setTextFormat(Qt.PlainText)
        for left, right in ((self.name, self.key), (self.status, self.clock)):
            row = QHBoxLayout()
            row.addWidget(left, 1)
            row.addWidget(right)
            column.addLayout(row)
        column.addWidget(self.note)
        self.toggle = QPushButton()
        self.toggle.setObjectName("toggle")
        column.addWidget(self.toggle)
        self.profiles = QListWidget()
        self.profiles.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.profiles.setTextElideMode(Qt.ElideRight)
        self.profiles.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        column.addWidget(self.profiles)
        buttons = QHBoxLayout()
        self.restore = QPushButton("主窗口")
        self.panic = QPushButton()
        self.panic.setObjectName("panic")
        buttons.addWidget(self.restore, 1)
        buttons.addWidget(self.panic, 2)
        column.addLayout(buttons)
        self.exit_button = QPushButton("退出工具")
        column.addWidget(self.exit_button)
        for control in (self.profiles, *self.findChildren(QPushButton)):
            control.setFocusPolicy(Qt.NoFocus)
            control.setCursor(Qt.PointingHandCursor)
        self.expand(False)

    def expand(self, expanded):
        self.expanded = expanded
        for control in (self.toggle, self.profiles, self.exit_button):
            control.setVisible(expanded)

    def configure(self, profiles, panic_key, dark):
        self.dark = dark
        paper, text, muted, line, tint, alert, accent = (
            ("#1c2130", "#eef2ff", "#bac6df", "#3c4961", "#283754", "#ff9aa6", "#a6c2ff")
            if dark else
            ("#ffffff", "#182340", "#5b6a86", "#dce3f0", "#eef3ff", "#bd3343", "#355fec")
        )
        self.setStyleSheet(f"""
            QFrame#floatingCard {{ background: {paper}; border: 1px solid {line}; border-radius: 14px; }}
            QLabel, QPushButton, QListWidget {{
                font: 13px "Microsoft YaHei UI"; color: {text}; background: transparent;
                border: none; padding: 0;
            }}
            QLabel#profileName {{ font-size: 15px; font-weight: 600; }}
            QLabel#hotkey {{ font-size: 12px; color: {accent}; background: {tint};
                             padding: 3px 7px; border-radius: 5px; }}
            QLabel#elapsed {{ font: 14px "Consolas"; }}
            QLabel#note {{ font-size: 12px; color: {muted}; }}
            QPushButton {{ border: 1px solid {line}; border-radius: 7px; min-height: 33px; }}
            QPushButton:hover, QListWidget::item:hover {{ background: {tint}; }}
            QPushButton#panic {{ color: {alert}; }}
            QPushButton#toggle {{ background: #355fec; border: none; color: white; }}
            QPushButton#toggle:hover {{ background: #456ffe; }}
            QListWidget::item {{ height: 31px; padding-left: 7px; border-radius: 5px; }}
            QListWidget::item:selected {{ color: {accent}; background: {tint}; }}
        """)
        self.panic.setText("急停 " + panic_key)
        self.profiles.clear()
        for name, key in profiles:
            item = QListWidgetItem(name + (f"    {key}" if key else ""))
            item.setData(Qt.UserRole, name)
            self.profiles.addItem(item)
        self.profiles.setFixedHeight(min(6, len(profiles)) * 31)

    def refresh(self, state, name, key, interval, message, mode_label):
        label, ring, ink = _STATES[state]
        self.key.setText(key or "未绑定")
        # A longer chord must leave enough space for the profile and emergency action.
        header = 48 + self.key.sizeHint().width()
        width = max(header + self.name.fontMetrics().horizontalAdvance(name),
                    self.panic.sizeHint().width() + 134)
        self.setFixedWidth(min(400, max(286, width)))
        room = self.width() - header
        self.name.setText(self.name.fontMetrics().elidedText(name, Qt.ElideRight, max(35, room)))
        self.status.setText("●  " + ("执行异常" if state == "error" else label))
        self.status.setStyleSheet(f"color: {ring if self.dark else ink};")
        info = mode_label if mode_label == "按住映射" else f"{interval} ms 间隔  ·  {mode_label}"
        self.note.setText(message or info)
        start = {
            "单次执行": "执行一次",
            "按住执行": "试运行一次",
            "按住映射": "点按一次",
        }.get(mode_label, "启动当前配置")
        self.toggle.setText(start if state in ("idle", "error") else "停止全部")
        for row in range(self.profiles.count()):
            if self.profiles.item(row).data(Qt.UserRole) == name:
                self.profiles.setCurrentRow(row)
                break

    def enterEvent(self, event):
        self.entered.emit()

    def leaveEvent(self, event):
        self.left.emit()


class FloatingBall(QWidget):
    restore_requested = Signal()
    toggle_requested = Signal()
    panic_requested = Signal()
    quit_requested = Signal()
    profile_requested = Signal(str)
    position_changed = Signal(int, int)

    def __init__(self):
        super().__init__(None, _FLAGS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(68, 68)
        self.setCursor(Qt.OpenHandCursor)
        self._locked = self._minimal = self._passthrough = False
        self._press = None
        self._dragging = False
        self._details = _Details(self)
        d = self._details
        self._click = QTimer(self, singleShot=True)
        self._click.timeout.connect(self.toggle_requested)
        self._dismiss = QTimer(self, singleShot=True, interval=330)
        self._dismiss.timeout.connect(d.hide)
        d.entered.connect(self._dismiss.stop)
        d.left.connect(self._dismiss.start)
        for btn, signal in (
            (d.panic, self.panic_requested), (d.restore, self.restore_requested),
            (d.toggle, self.toggle_requested), (d.exit_button, self.quit_requested),
        ):
            btn.clicked.connect(lambda checked=False, sig=signal: self._invoke(sig))
        d.profiles.itemClicked.connect(
            lambda item: self._invoke(self.profile_requested, item.data(Qt.UserRole))
        )
        self._status = ("idle", "默认配置", "", 200, "", "顺序循环")
        self.configure([], "Pause", False, False)
        app = QApplication.instance()
        for screen in app.screens():
            self._watch_screen(screen)
        app.screenAdded.connect(self._watch_screen)
        app.screenRemoved.connect(self._reposition)

    def _watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self._reposition)

    def cancel_pending_click(self):
        """Call on global emergency stops, even when the engine was already idle."""
        self._click.stop()
        # A button that is still down must not arm a fresh timer after panic.
        if self._press is not None and not self._dragging:
            self._press = None
            self.setCursor(Qt.PointingHandCursor if self._locked else Qt.OpenHandCursor)

    def _invoke(self, signal, *args):
        self.cancel_pending_click()
        self._details.hide()
        signal.emit(*args)

    def configure(self, profiles: list[tuple[str, str]], panic_key: str, click_toggle: bool, dark: bool):
        self.cancel_pending_click()
        self._click_toggle = click_toggle
        self._details.configure(profiles, panic_key, dark)
        self._details.refresh(*self._status)
        self._place_details()

    def apply_settings(self, settings):
        self.cancel_pending_click()
        self._press = None
        self._locked = settings.ball_locked
        self._minimal = settings.ball_minimal
        passthrough = settings.ball_passthrough and bool(settings.float_key)
        if passthrough != self._passthrough:
            # Changing native window flags hides the widget and may reset its position.
            visible, position = self.isVisible(), self.pos()
            self._passthrough = passthrough
            self.setWindowFlag(Qt.WindowTransparentForInput, passthrough)
            self.move(position)
            if visible:
                self.show()
        self.setFixedSize(settings.ball_size, settings.ball_size)
        self.setWindowOpacity(settings.ball_opacity / 100)
        self.setCursor(Qt.PointingHandCursor if self._locked else Qt.OpenHandCursor)
        self._reposition()
        self.update()

    def set_status(self, state: str, name: str, hotkey: str, interval: int, elapsed: str, message: str,
                   mode_label: str = "顺序循环"):
        self._details.clock.setText(elapsed if state == "running" else "")
        new_status = (state, name, hotkey, interval, message, mode_label)
        if self._status == new_status:
            return
        self.cancel_pending_click()
        self._status = new_status
        self.setAccessibleName(f"{name}，{hotkey}，{_STATES[state][0]}")
        self._details.refresh(*new_status)
        self._place_details()
        self.update()

    def _area(self, point):
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        return screen.availableGeometry()

    def show_at(self, position: tuple[int, int] | None):
        if position is None:
            area = QApplication.primaryScreen().availableGeometry()
            target = QPoint(area.right() - self.width() - 26, area.center().y() - self.height() // 2)
        else:
            target = QPoint(*position)
        self.move(_bounded(target, self._area(target + self.rect().center()), self))
        self.show()

    def _reposition(self):
        if self.isVisible():
            self.move(_bounded(self.pos(), self._area(self.geometry().center()), self))
            self._place_details()

    def _place_details(self):
        d = self._details
        if not d.isVisible():
            return
        d.adjustSize()
        ball = self.geometry()
        area = self._area(ball.center())
        x = ball.left() - d.width() - 8
        if x < area.left():
            x = ball.right() + 9
        d.move(_bounded(QPoint(x, ball.center().y() - d.height() // 2), area, d))

    def _show_details(self, expanded=False):
        if self._passthrough:
            return
        self._dismiss.stop()
        self._details.expand(expanded)
        self._details.show()
        self._place_details()

    def hideEvent(self, event):
        self.cancel_pending_click()
        self._dismiss.stop()
        self._details.hide()
        self._press = None
        self.setCursor(Qt.PointingHandCursor if self._locked else Qt.OpenHandCursor)
        super().hideEvent(event)

    def enterEvent(self, event):
        self._dismiss.stop()
        if self._press is None and not self._details.isVisible():
            self._show_details()

    def leaveEvent(self, event):
        self._dismiss.start()

    def mousePressEvent(self, event):
        if self._passthrough:
            return
        self.cancel_pending_click()
        if event.button() == Qt.RightButton:
            self._show_details(True)
        elif event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._offset = self._press - self.pos()
            self._dragging = False
            if not self._locked:
                self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._press is None:
            return
        point = event.globalPosition().toPoint()
        if not self._dragging and (point - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._dragging = True
        self._details.hide()
        if not self._locked:
            self.move(_bounded(point - self._offset, self._area(point), self))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self._press is None:
            return
        self._press = None
        self.setCursor(Qt.PointingHandCursor if self._locked else Qt.OpenHandCursor)
        if self._dragging:
            if not self._locked:
                self.position_changed.emit(self.x(), self.y())
        elif self._click_toggle:
            # A left double click must restore the window without toggling the macro.
            self._click.start(QApplication.doubleClickInterval())
        else:
            self._show_details()

    def mouseDoubleClickEvent(self, event):
        if not self._passthrough and event.button() == Qt.LeftButton:
            self._press = None
            self._invoke(self.restore_requested)

    def paintEvent(self, event):
        state, name, key = self._status[:3]
        painter = QPainter(self)
        draw_ball(painter, self.width(), self._minimal, state, name, key)
        painter.end()
