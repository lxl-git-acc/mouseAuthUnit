"""Hotkey capture and preferences for the macro editor."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QMessageBox

from hotkeys import normalize_hotkey, probe_hotkey
from profiles import THEMES, Settings, validate_bindings
from widgets import button, column, label, refresh_icons, row


class CaptureDialog(QDialog):
    def __init__(self, parent, title, manager, optional):
        super().__init__(parent)
        self.setWindowTitle("录入热键")
        self.setMinimumWidth(425)
        self.value = None
        self.manager = manager
        layout = column(self, (24, 20, 24, 20), 16)
        layout.addWidget(label(title, "brand"))
        layout.addWidget(label("请按下组合键、功能键或鼠标侧键", "title"))
        layout.addWidget(label("字母和数字需搭配 Ctrl 或 Alt。按 Esc 取消。", "note"))
        buttons = row()
        if optional:
            buttons.addWidget(button("解除绑定", lambda: self.record("")))
        buttons.addStretch()
        buttons.addWidget(button("取消", self.reject))
        layout.addLayout(buttons)
        self.timer = QTimer(self, singleShot=True, interval=15000)
        self.timer.timeout.connect(self.reject)

    def showEvent(self, event):
        super().showEvent(event)
        self.manager.begin_capture()
        self.timer.start()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible():
            self.reject()
        super().changeEvent(event)

    def done(self, code):
        self.manager.cancel_capture()
        self.timer.stop()
        super().done(code)

    def record(self, value):
        self.value = value
        if value is None:
            self.reject()
        else:
            self.accept()


def assign_key(parent, manager, settings, owner, attr, title):
    capture = CaptureDialog(parent, title, manager, attr != "panic_key")
    accepted = capture.exec() == QDialog.DialogCode.Accepted
    capture.deleteLater()
    if not accepted:
        return False
    before = getattr(owner, attr)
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
        self.setMinimumWidth(490)
        self.settings = deepcopy(settings)
        self.manager = manager
        layout = column(self, (26, 22, 26, 22), 16)
        layout.addWidget(label("全局热键", "brand"))
        form = QFormLayout()
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.key_buttons = {}
        for attr, title in (("panic_key", "紧急停止"), ("current_key", "当前配置启停"),
                            ("float_key", "收起或展开主窗口")):
            btn = button(getattr(settings, attr) or "未绑定", None, "binding", "key", "点击后录入热键")
            btn.clicked.connect(lambda _=False, a=attr, t=title: self.capture(a, t))
            form.addRow(label(title), btn)
            self.key_buttons[attr] = btn
        layout.addLayout(form)
        layout.addWidget(label("点击上方按键重新录入。急停键必须保留，建议选用单键。", "muted"))
        self.exclusive = QComboBox()
        self.exclusive.addItems(["独占模式", "共享模式"])
        self.exclusive.setCurrentIndex(0 if settings.exclusive else 1)
        self.theme = QComboBox()
        self.theme.addItems(["跟随系统", "浅色", "深色"])
        self.theme.setCurrentIndex(THEMES.index(settings.theme))
        fields = row(gap=16)
        for title, field in (("热键响应", self.exclusive), ("界面主题", self.theme)):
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
        self.click_toggle = QCheckBox("单击悬浮球启停当前配置")
        self.click_toggle.setChecked(settings.click_toggle)
        layout.addWidget(self.click_toggle)
        layout.addWidget(label("双击恢复窗口，右键切换配置或紧急停止。", "muted"))
        controls = row()
        controls.addStretch()
        controls.addWidget(button("取消", self.reject))
        controls.addWidget(button("保存全部设置", self.accept, "primary"))
        layout.addLayout(controls)
        refresh_icons(self, parent.colors)

    def capture(self, attr, title):
        if assign_key(self, self.manager, self.settings, self.settings, attr, title):
            self.key_buttons[attr].setText(getattr(self.settings, attr) or "未绑定")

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
        super().accept()
