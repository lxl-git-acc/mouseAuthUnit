"""Hotkey capture and preferences for the macro editor."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QFrame, QGraphicsOpacityEffect, QLineEdit,
    QMessageBox, QSlider, QTabWidget, QWidget,
)

from floating import draw_ball
from hotkeys import normalize_hotkey, probe_hotkey
from profiles import THEMES, Settings, validate_bindings
from widgets import CheckBox, ChoiceBox, button, column, icon, label, palette, refresh_icons, row


def _footer(parent):
    footer = QFrame()
    footer.setStyleSheet("QFrame#dialogFooter {border-top:1px solid %(line)s;}" % parent.colors)
    footer.setObjectName("dialogFooter")
    controls = row(footer, (0, 14, 0, 0), 10)
    parent.layout().addWidget(footer)
    return controls


class ProfileNameDialog(QDialog):
    """Keep the proposed name editable when it collides with another profile."""

    def __init__(self, parent, title, initial=""):
        super().__init__(parent)
        self.colors = parent.colors
        self.setWindowTitle(title)
        self.setMinimumWidth(396)
        self.names = {p.name for p in parent.settings.profiles}
        self.initial = initial
        layout = column(self, (22, 20, 22, 16), 10)
        layout.addWidget(label("配置名称", "label"))
        self.field = QLineEdit(initial)
        self.field.setAccessibleName("配置名称")
        self.field.setPlaceholderText("例如：按住说话")
        self.field.selectAll()
        layout.addWidget(self.field)
        self.hint = label("", "note")
        layout.addWidget(self.hint)
        actions = _footer(self)
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        self.confirm = button("重命名" if initial else "新建", self.accept, "primary")
        self.confirm.setDefault(True)
        actions.addWidget(self.confirm)
        self.field.textChanged.connect(self._validate)
        self._validate()

    def _validate(self):
        name = self.field.text().strip()
        duplicate = name != self.initial and name in self.names
        self.confirm.setEnabled(bool(name) and name not in self.names)
        self.hint.setText("该名称已被使用，请换一个。" if duplicate else "名称不能与其他配置重复。")
        self.hint.setStyleSheet("color:" + self.colors["red" if duplicate else "muted"])


class CaptureDialog(QDialog):
    def __init__(self, parent, title, manager, optional, current=None):
        super().__init__(parent)
        self.setWindowTitle("录入热键")
        self.setMinimumWidth(432)
        self.colors = getattr(parent, "colors", palette(False))
        self.value = None
        self.manager = manager
        layout = column(self, (24, 22, 24, 18), 16)
        heading = row()
        heading.addWidget(label(title, "brand"))
        heading.addStretch()
        heading.addWidget(label("当前按键", "note"))
        heading.addWidget(label(current or "未绑定", "label"))
        layout.addLayout(heading)
        field = QFrame()
        field.setObjectName("captureField")
        field.setStyleSheet("""
            #captureField {background:%(tint)s; border:1px solid %(blue)s; border-radius:9px;}
            #captureField QLabel {color:%(blue)s;}
        """ % self.colors)
        prompt = row(field, (16, 18, 16, 18), 10)
        key = label()
        key.setPixmap(icon("key", self.colors["blue"], 22).pixmap(22, 22))
        prompt.addWidget(key)
        prompt.addWidget(label("请按下新的热键", "brand"))
        prompt.addStretch()
        self.countdown = label("", "note")
        prompt.addWidget(self.countdown)
        layout.addWidget(field)
        layout.addWidget(label("可用功能键、鼠标侧键或组合键。\n字母和数字需搭配 Ctrl 或 Alt。按 Esc 取消。", "note"))
        buttons = _footer(self)
        if optional and current != "":
            buttons.addWidget(button("解除绑定", lambda: self.record(""), "panic"))
        buttons.addStretch()
        buttons.addWidget(button("取消", self.reject))
        self.timer = QTimer(self, singleShot=True, interval=15000)
        self.timer.timeout.connect(self.reject)
        self._tick = QTimer(self, interval=250)
        self._tick.timeout.connect(self._update_countdown)

    def _update_countdown(self):
        seconds = max(0, min(15, (self.timer.remainingTime() + 999) // 1000))
        self.countdown.setText(f"{seconds} 秒后取消")

    def showEvent(self, event):
        super().showEvent(event)
        self.manager.begin_capture()
        self.timer.start()
        self._update_countdown()
        self._tick.start()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible():
            self.reject()
        super().changeEvent(event)

    def done(self, code):
        self.manager.cancel_capture()
        self.timer.stop()
        self._tick.stop()
        super().done(code)

    def record(self, value):
        self.value = value
        if value is None:
            self.reject()
        else:
            self.accept()


def assign_key(parent, manager, settings, owner, attr, title):
    before = getattr(owner, attr)
    capture = CaptureDialog(parent, title, manager, attr != "panic_key", before)
    accepted = capture.exec() == QDialog.DialogCode.Accepted
    capture.deleteLater()
    if not accepted:
        return False
    try:
        value = normalize_hotkey(capture.value)
        setattr(owner, attr, value)
        validate_bindings(settings)
    except ValueError as exc:
        setattr(owner, attr, before)
        QMessageBox.warning(parent, "无法绑定", str(exc))
        return False
    warning = probe_hotkey(value)
    if warning and QMessageBox.question(
        parent, "可能存在热键冲突", warning + "\n仍要使用这个热键吗？",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    ) != QMessageBox.StandardButton.Yes:
        setattr(owner, attr, before)
        return False
    return True


class Preferences(QDialog):
    def __init__(self, parent, manager, settings: Settings):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(500)
        self.colors = parent.colors
        self.settings = deepcopy(settings)
        self.manager = manager
        compact = self.screen().availableGeometry().height() < 540
        outer = column(self, (24, 4, 24, 10), 8) if compact else column(self, (24, 8, 24, 18), 14)
        tabs = QTabWidget()
        tabs.setStyleSheet("""
            QTabWidget::pane {border:0; border-top:1px solid %(line)s;}
            QTabBar::tab {padding:11px 16px; color:%(text)s; border-bottom:2px solid transparent;}
            QTabBar::tab:selected {color:%(blue)s; font-weight:600; border-bottom-color:%(blue)s;}
            QTabBar::tab:hover {background:%(tint)s;}
            QCheckBox:disabled {color:%(muted)s;}
            QSlider {background:transparent;}
            QSlider::groove:horizontal {height:5px; background:%(line)s; border-radius:2px;}
            QSlider::sub-page:horizontal {background:%(blue)s; border-radius:2px;}
            QSlider::handle:horizontal {width:12px; margin:-5px 0; background:%(paper)s;
                                        border:2px solid %(blue)s; border-radius:7px;}
            QSlider:focus::handle:horizontal {background:%(tint)s;}
            QFrame#preview {background:%(side)s; border:1px solid %(line)s; border-radius:10px;}
            QLabel#value {color:%(blue)s; font-size:13px; font-weight:600;}
        """ % self.colors)
        outer.addWidget(tabs)
        general, overlay = QWidget(), QWidget()
        tabs.addTab(general, icon("key", self.colors["text"]), "热键与常规")
        tabs.addTab(overlay, icon("orb", self.colors["text"]), "悬浮球")
        layout = column(general, (1, 10 if compact else 18, 1, 4), 6 if compact else 10)
        heading = row()
        heading.addWidget(label("全局热键", "label"))
        heading.addStretch()
        heading.addWidget(label("点击按键录入，急停键必须保留", "muted"))
        layout.addLayout(heading)
        form = QFormLayout()
        form.setSpacing(6 if compact else 10)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.key_buttons = {}
        for attr, title in (("panic_key", "紧急停止"), ("current_key", "当前配置启停"),
                            ("float_key", "收起或展开主窗口")):
            btn = button("", None, "binding", "key")
            btn.clicked.connect(lambda _=False, a=attr, t=title: self.capture(a, t))
            form.addRow(label(title), btn)
            self.key_buttons[attr] = btn
            self._key_label(btn, title, getattr(settings, attr))
        layout.addLayout(form)
        layout.addSpacing(2)
        self.exclusive = ChoiceBox()
        self.exclusive.addItems(["独占模式", "共享模式"])
        self.exclusive.setCurrentIndex(0 if settings.exclusive else 1)
        self.theme = ChoiceBox()
        self.theme.addItems(["跟随系统", "浅色", "深色"])
        self.theme.setCurrentIndex(THEMES.index(settings.theme))
        fields = row(gap=16)
        for title, field in (("热键响应", self.exclusive), ("界面主题", self.theme)):
            field.setAccessibleName(title)
            group = column(gap=6)
            group.addWidget(label(title, "label"))
            group.addWidget(field)
            fields.addLayout(group, 1)
        layout.addLayout(fields)
        self.explain = label("", "note")
        self.explain.setWordWrap(True)
        self.exclusive.currentIndexChanged.connect(self.describe)
        self.describe()
        layout.addWidget(self.explain)
        self.sound = CheckBox("启停时播放提示音")
        self.sound.setChecked(settings.sound)
        layout.addWidget(self.sound)
        layout.addStretch()
        self._build_overlay(overlay, compact)
        controls = _footer(self)
        controls.addStretch()
        controls.addWidget(button("取消", self.reject))
        controls.addWidget(button("保存全部", self.accept, "primary", tip="保存所有配置和设置"))
        refresh_icons(self, parent.colors)

    @staticmethod
    def _key_label(btn, title, key):
        btn.setText("  " + (key or "未绑定 · 点击录入"))
        btn.setToolTip(f"点击设置{title}的热键")
        btn.setAccessibleName(f"{title}，{key or '未绑定'}")

    def _build_overlay(self, page, compact):
        layout = column(page, (1, 10 if compact else 18, 1, 4), 8 if compact else 14)
        appearance = row(gap=20)
        frame = QFrame()
        frame.setObjectName("preview")
        frame.setFixedSize(118, 118)
        self.preview = label()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setAccessibleName("运行中的悬浮球预览")
        column(frame).addWidget(self.preview)
        self.opacity_effect = QGraphicsOpacityEffect(self.preview)
        self.preview.setGraphicsEffect(self.opacity_effect)
        appearance.addWidget(frame)
        sliders = column(gap=14)
        appearance.addLayout(sliders, 1)
        layout.addLayout(appearance)

        def slider(title, lower, upper, initial, unit):
            group = column(gap=6)
            header = row()
            header.addWidget(label(title, "label"))
            header.addStretch()
            value = label(f"{initial}{unit}", "value")
            header.addWidget(value)
            group.addLayout(header)
            control = QSlider(Qt.Horizontal)
            control.setAccessibleName(title)
            control.setCursor(Qt.PointingHandCursor)
            control.setRange(lower, upper)
            control.setValue(initial)
            control.valueChanged.connect(lambda n: value.setText(f"{n}{unit}"))
            group.addWidget(control)
            sliders.addLayout(group, 1)
            return control

        s = self.settings
        self.ball_size = slider("悬浮球大小", 36, 96, s.ball_size, " 像素")
        self.ball_opacity = slider("不透明度", 30, 100, s.ball_opacity, "%")
        self.ball_minimal = CheckBox("极简模式（仅状态点）")
        self.ball_locked = CheckBox("锁定位置")
        self.ball_passthrough = CheckBox("鼠标穿透")
        self.click_toggle = CheckBox("单击启停当前配置")
        self.ball_minimal.setChecked(s.ball_minimal)
        self.ball_locked.setChecked(s.ball_locked)
        self.ball_passthrough.setChecked(s.ball_passthrough)
        self.click_toggle.setChecked(s.click_toggle)
        layout.addWidget(label("显示与操作", "label"))
        for left, right in ((self.ball_minimal, self.ball_locked), (self.click_toggle, self.ball_passthrough)):
            options = row()
            options.addWidget(left, 1)
            options.addWidget(right, 1)
            layout.addLayout(options)
        restore = row(gap=14)
        restore.addWidget(label("恢复主窗口"))
        self.restore_key = button("", lambda: self.capture("float_key", "收起或展开主窗口"),
                                  "binding", "key")
        restore.addWidget(self.restore_key, 1)
        layout.addLayout(restore)
        self.overlay_hint = label("", "note")
        self.overlay_hint.setWordWrap(True)
        layout.addWidget(self.overlay_hint)
        layout.addStretch()
        self.ball_size.valueChanged.connect(self._preview)
        self.ball_opacity.valueChanged.connect(self._preview)
        self.ball_minimal.toggled.connect(self._preview)
        self.ball_passthrough.toggled.connect(self._describe_overlay)
        self._preview()
        self._describe_overlay()

    def _preview(self):
        size = self.ball_size.value()
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        draw_ball(painter, size, self.ball_minimal.isChecked(), "running", "", "Mouse4")
        painter.end()
        self.preview.setPixmap(pixmap)
        self.opacity_effect.setOpacity(self.ball_opacity.value() / 100)

    def _describe_overlay(self):
        key = self.settings.float_key
        self._key_label(self.restore_key, "恢复主窗口", key)
        self.ball_passthrough.setEnabled(bool(key))
        if not key:
            self.ball_passthrough.setChecked(False)
        passthrough = self.ball_passthrough.isChecked()
        self.ball_locked.setEnabled(not passthrough)
        self.click_toggle.setEnabled(not passthrough)
        if passthrough:
            hint = f"鼠标操作会穿过悬浮球。按 {key} 恢复主窗口，按 {self.settings.panic_key} 急停。"
        elif not key:
            hint = "请先绑定恢复主窗口的热键，才能开启鼠标穿透。"
        else:
            hint = "双击恢复主窗口，右键切换配置或急停。开启穿透后请用热键恢复窗口。"
        self.overlay_hint.setText(hint)

    def capture(self, attr, title):
        if assign_key(self, self.manager, self.settings, self.settings, attr, title):
            self._key_label(self.key_buttons[attr], title, getattr(self.settings, attr))
            self._describe_overlay()

    def describe(self):
        self.explain.setText(
            "尽量拦截匹配热键的主键。修饰键仍会传递，部分应用可能同时响应。"
            if self.exclusive.currentIndex() == 0 else
            "热键也会传给前台窗口。请避免与目标应用的快捷键重复。"
        )

    def accept(self):
        self.settings.exclusive = self.exclusive.currentIndex() == 0
        self.settings.click_toggle = self.click_toggle.isChecked()
        self.settings.theme = THEMES[self.theme.currentIndex()]
        self.settings.sound = self.sound.isChecked()
        self.settings.ball_size = self.ball_size.value()
        self.settings.ball_opacity = self.ball_opacity.value()
        self.settings.ball_minimal = self.ball_minimal.isChecked()
        self.settings.ball_locked = self.ball_locked.isChecked()
        self.settings.ball_passthrough = self.ball_passthrough.isChecked()
        super().accept()
