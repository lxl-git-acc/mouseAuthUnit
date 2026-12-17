"""MouseMacroTool — Windows macro editor and application entry point."""

from __future__ import annotations

import shutil
import sys
from datetime import datetime

from PySide6.QtCore import QEvent, QLockFile, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QInputDialog, QMessageBox, QScrollArea, QSizeGrip,
    QSizePolicy, QSpinBox, QWidget,
)

from dialogs import CaptureDialog, Preferences, assign_key
from floating import FloatingBall
from hotkeys import HotkeyManager, probe_hotkey
from input_controller import InputController
from profiles import (
    Profile, bindings, config_path, default_settings, load_config, load_position,
    next_hotkey, save_config, save_position,
)
from runtime import Runtime
from widgets import (
    ActionEditor, ProfileButton, TitleBar, button, column, icon, label, palette,
    refresh_icons, row, styles,
)

APP_TITLE = "鼠标宏工具"
STATES = {
    "idle": ("已停止", "muted", "side"),
    "starting": ("准备启动", "amber", "cream"),
    "waiting": ("等待松键", "amber", "cream"),
    "running": ("运行中", "green", "mint"),
    "switching": ("切换中", "amber", "cream"),
    "stopping": ("停止中", "amber", "cream"),
    "error": ("执行异常", "red", "rose"),
}


class MacroApp(QWidget):
    triggered = Signal(str)
    captured = Signal(object)

    def __init__(self, *, manager_factory=HotkeyManager, controller=None, settings=None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(icon("logo", "#ffffff", 64))
        self.resize(914, 596)
        self.setMinimumSize(798, 535)
        self.settings = settings if settings is not None else load_config()
        self._closing = False
        self._dirty = False
        self._loading = True
        self._listener_failed = False
        self._last_notice = ""
        self._position = load_position()
        self.triggered.connect(self._on_trigger, Qt.ConnectionType.QueuedConnection)
        self.captured.connect(self._on_capture, Qt.ConnectionType.QueuedConnection)
        self.hotkeys = manager_factory(self.triggered.emit, self.captured.emit)
        self.runtime = Runtime(controller or InputController(), self.hotkeys.released, self._prepare)
        self.runtime.changed.connect(self._refresh_state)
        self.ball = FloatingBall()
        self.ball.restore_requested.connect(self.restore)
        self.ball.toggle_requested.connect(self.toggle_current)
        self.ball.profile_requested.connect(self._activate)
        self.ball.panic_requested.connect(self.emergency_stop)
        self.ball.quit_requested.connect(self.close)
        self.ball.position_changed.connect(self._save_position)
        self._build()
        self._apply_theme()
        self._sync_bindings()
        self._select(self.settings.active_profile)
        self.hotkeys.start()
        self.clock = QTimer(self, interval=500)
        self.clock.timeout.connect(self._tick)
        self.clock.start()
        QApplication.styleHints().colorSchemeChanged.connect(self._system_theme)
        self._check_conflicts()
        if self.settings.load_warning:
            self._notice(self.settings.load_warning, True)

    @property
    def current(self):
        return next(p for p in self.settings.profiles if p.name == self.settings.active_profile)

    def _build(self):
        layout = column(self)
        shell = QFrame()
        shell.setObjectName("shell")
        layout.addWidget(shell)
        body = column(shell, (1, 1, 1, 1), 0)
        bar = TitleBar()
        bar.setObjectName("header")
        head = row(bar, (21, 12, 12, 12), 9)
        logo = label()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        head.addWidget(logo)
        head.addWidget(label(APP_TITLE, "brand"))
        head.addStretch()
        self.preferences = button("", self._preferences, "flat", "settings", "设置 · 全局热键、悬浮球与主题")
        head.addWidget(self.preferences)
        head.addWidget(button(" 收为悬浮球", self.collapse, "float", "orb"))
        head.addWidget(button("", self.collapse, "flat", "minus", "最小化为悬浮球"))
        head.addWidget(button("", self.close, "exit", "close", "退出并停止宏"))
        body.addWidget(bar)

        content = row(gap=0)
        body.addLayout(content, 1)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(243)
        content.addWidget(side)
        sidebar = column(side, (13, 21, 13, 18), 13)
        top = row(margins=(8, 0, 9, 0))
        top.addWidget(label("本地配置", "label"))
        top.addStretch()
        self.total = label("", "muted")
        top.addWidget(self.total)
        sidebar.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        items = QWidget()
        self.items = column(items, gap=5)
        self.items.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(items)
        sidebar.addWidget(self.scroll, 1)
        self.new_btn = button(" 新建配置", self._new, "", "plus")
        sidebar.addWidget(self.new_btn)

        form = column(margins=(28, 21, 28, 19), gap=16)
        content.addLayout(form, 1)
        heading = row(gap=5)
        self.title = label("", "title")
        self.title.setMinimumWidth(30)
        self.title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.rename_btn = button("", self._rename, "flat", "edit", "重命名")
        self.delete_btn = button("", self._delete, "flat", "trash", "删除配置")
        heading.addWidget(self.title)
        heading.addWidget(self.rename_btn)
        heading.addWidget(self.delete_btn)
        heading.addStretch()
        self.status = label()
        heading.addWidget(self.status)
        form.addLayout(heading)

        fields = row(gap=18)
        self.binding = button("未绑定", self._bind, "binding", "key", "点击重新录入或解除绑定")
        self.delay = QSpinBox()
        self.delay.setRange(0, 3_600_000)
        self.delay.setSingleStep(10)
        self.delay.setSuffix("  ms")
        self.delay.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.delay.setAccessibleName("动作间隔（毫秒）")
        self.delay.valueChanged.connect(self._edited)
        for title, field in (("启停热键", self.binding), ("动作间隔", self.delay)):
            group = column(gap=7)
            group.addWidget(label(title, "label"))
            group.addWidget(field)
            fields.addLayout(group, 1)
        form.addLayout(fields)

        area = column(gap=7)
        line = row()
        line.addWidget(label("动作序列", "label"))
        line.addStretch()
        self.help = button(" 语法参考", self._help, "hint", "help")
        line.addWidget(self.help)
        area.addLayout(line)
        box = QFrame()
        box.setObjectName("editor")
        inside = column(box, (1, 6, 1, 2), 3)
        self.editor = ActionEditor()
        self.editor.textChanged.connect(self._edited)
        inside.addWidget(self.editor, 1)
        codefoot = QFrame()
        codefoot.setObjectName("codefoot")
        notes = row(codefoot, (13, 9, 14, 8))
        self.repeat_icon = label()
        notes.addWidget(self.repeat_icon)
        notes.addWidget(label("顺序循环", "muted"))
        notes.addStretch()
        self.count = label("", "muted")
        notes.addWidget(self.count)
        inside.addWidget(codefoot)
        area.addWidget(box, 1)
        form.addLayout(area, 1)
        self.notice = label("", "note")
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.notice.setHidden(True)
        form.addWidget(self.notice)

        bottom = QFrame()
        bottom.setObjectName("footer")
        foot = row(bottom, (20, 15, 7, 15), 11)
        self.save_btn = button(" 保存全部", self._save, "", "save")
        foot.addWidget(self.save_btn)
        self.mode = button("", self._preferences, "hint", "settings", "调整热键响应和主题")
        foot.addWidget(self.mode)
        foot.addStretch()
        self.panic_btn = button("紧急停止", self.emergency_stop, "panic")
        self.toggle_btn = button("启动", self._button_toggle, "primary", "play")
        foot.addWidget(self.panic_btn)
        foot.addWidget(self.toggle_btn)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignBottom)
        body.addWidget(bottom)
        self._controls = [self.new_btn, self.rename_btn, self.delete_btn, self.binding,
                          self.preferences, self.mode, self.save_btn, self.help, self.scroll]

    def _system_theme(self, *_):
        if self.settings.theme == "system":
            self._apply_theme()
            self._sync_bindings()
            self._refresh_state()

    def _apply_theme(self):
        scheme = QApplication.styleHints().colorScheme()
        self.dark = self.settings.theme == "dark" or (
            self.settings.theme == "system" and scheme == Qt.ColorScheme.Dark)
        self.colors = palette(self.dark)
        with QSignalBlocker(self.editor), QSignalBlocker(self.delay):
            self.setStyleSheet(styles(self.colors))
            self.editor.set_colors(self.colors)
        refresh_icons(self, self.colors)
        self.repeat_icon.setPixmap(icon("loop", self.colors["muted"]).pixmap(15, 15))

    def _notice(self, text="", error=False):
        self._last_notice = text
        self.notice.setToolTip(text)
        color = self.colors["red" if error else "muted"]
        self.notice.setStyleSheet(f"color:{color}")
        self.notice.setVisible(bool(text))
        self._elide()

    def _elide(self):
        width = max(self.width()-565, 150)
        name = self.settings.active_profile
        self.title.setText(self.title.fontMetrics().elidedText(name, Qt.ElideRight, width))
        self.title.setToolTip(name)
        self.notice.setText(self.notice.fontMetrics().elidedText(
            self._last_notice.replace("\n", "  "), Qt.ElideRight, self.width()-312))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "notice"):
            self._elide()

    def _sync_bindings(self):
        s = self.settings
        self.hotkeys.update(bindings(s), s.exclusive)
        self.ball.configure([(p.name, p.hotkey) for p in s.profiles],
                            s.panic_key, s.click_toggle, self.dark)
        self.panic_btn.setText("紧急停止   " + self._compact(s.panic_key))
        self.panic_btn.setToolTip("紧急停止  " + s.panic_key)
        self.mode.setText("  独占模式" if s.exclusive else "  共享模式")
        self._rebuild_sidebar()

    @staticmethod
    def _compact(key):
        if len(key) <= 16:
            return key
        return key.replace("Ctrl+", "C+").replace("Alt+", "A+").replace("Shift+", "S+")

    def _rebuild_sidebar(self):
        while self.items.count():
            old = self.items.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.total.setText(f"{len(self.settings.profiles)} 组")
        for profile in self.settings.profiles:
            active = profile.name == self.settings.active_profile
            item = ProfileButton(profile, active, self.colors)
            item.clicked.connect(lambda _=False, name=profile.name: self._select(name))
            self.items.addWidget(item)
            if active:
                self._selected = item
        QTimer.singleShot(0, self, self._reveal)

    def _reveal(self):
        if self.isVisible():
            self.scroll.ensureWidgetVisible(self._selected, 0, 6)

    def _select(self, name):
        self.settings.active_profile = name
        p = self.current
        self._loading = True
        self.binding.setText("  " + (p.hotkey or "未绑定 · 点击录入"))
        self.delay.setValue(p.interval_ms)
        self.editor.setPlainText(p.sequence)
        self._loading = False
        self._update_count()
        self._rebuild_sidebar()
        self._elide()
        self._refresh_state()

    def _update_count(self):
        count = sum(1 for s in self.current.sequence.splitlines() if s.strip() and not s.lstrip().startswith("#"))
        self.count.setText(f"{count} 个动作")

    def _edited(self):
        if self._loading or self.runtime.busy:
            return
        if (self.current.interval_ms, self.current.sequence) == (self.delay.value(), self.editor.toPlainText()):
            return
        self.current.interval_ms = self.delay.value()
        self.current.sequence = self.editor.toPlainText()
        self._update_count()
        self._changed()

    def _changed(self):
        self._dirty = True
        if self.runtime.state == "error":
            self.runtime.stop()
        self._notice("有未保存的修改")

    def _prompt(self, title, initial=""):
        name, accepted = QInputDialog.getText(self, title, "配置名称", text=initial)
        name = name.strip()
        if not accepted or (name == initial and initial):
            return None
        if not name or any(p.name == name for p in self.settings.profiles):
            self._notice("配置名称不能为空或重复。", True)
            return None
        return name

    def _new(self):
        name = self._prompt("新建配置")
        if name:
            self.settings.profiles.append(Profile(name, next_hotkey(self.settings)))
            self._changed()
            self._select(name)
            self._sync_bindings()
            self._check_conflicts()

    def _rename(self):
        name = self._prompt("重命名配置", self.current.name)
        if name:
            self.current.name = name
            self._select(name)
            self._sync_bindings()
            self._changed()

    def _delete(self):
        if len(self.settings.profiles) <= 1:
            return
        if QMessageBox.question(self, "删除配置", f"确定删除“{self.current.name}”吗？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.settings.profiles.remove(self.current)
            self._select(self.settings.profiles[0].name)
            self._sync_bindings()
            self._changed()

    def _bind(self):
        if assign_key(self, self.hotkeys, self.settings, self.current, "hotkey", "配置启停热键"):
            self._sync_bindings()
            self.binding.setText("  " + (self.current.hotkey or "未绑定 · 点击录入"))
            self._changed()
            self._refresh_state()

    def _preferences(self):
        dlg = Preferences(self, self.hotkeys, self.settings)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        dlg.deleteLater()
        if accepted:
            try:
                save_config(dlg.settings)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法保存设置", str(exc))
                return
            self.settings = dlg.settings
            self._dirty = False
            self._apply_theme()
            self._sync_bindings()
            self._refresh_state()
            self._notice("配置与设置已保存")
            self._check_conflicts()

    def _check_conflicts(self):
        warnings = [warning for key in bindings(self.settings).values()
                    if (warning := probe_hotkey(key))]
        if warnings:
            self._notice("\n".join(warnings), True)

    def _help(self):
        QMessageBox.information(self, "动作语法", (
            "每行一个动作，按顺序循环。以 # 开头的行会被忽略。\n\n"
            "a、回车、ctrl+c　　 单键或组合键\n"
            "hold:w、持续:w　　 按住直到停止或切换\n"
            "mouse:left　　　 　 单击左键，支持 right / middle\n"
            "text:你好　　　　 　 输入文本\n"
            "wait:500　　　　 　 单独等待 500 毫秒\n\n"
            "除等待外，每个动作后均会加上动作间隔。"
        ))

    def _save(self):
        try:
            save_config(self.settings)
        except (ValueError, OSError) as exc:
            self._notice(str(exc), True)
            return False
        self._dirty = False
        self._notice("全部配置已保存")
        self._rebuild_sidebar()
        self._check_conflicts()
        return True

    @Slot(object)
    def _on_capture(self, value):
        dlg = QApplication.activeModalWidget()
        if isinstance(dlg, CaptureDialog):
            dlg.record(value)

    @Slot(str)
    def _on_trigger(self, command):
        if self._closing:
            return
        if command == "panic":
            self.emergency_stop()
            return
        if QApplication.activeModalWidget() is not None:
            return
        if command == "float":
            self.restore() if self.ball.isVisible() else self.collapse()
        elif command == "current":
            self.toggle_current()
        elif command.startswith("profile:"):
            self._activate(command[8:])

    def _activate(self, name):
        if not self._closing and any(p.name == name for p in self.settings.profiles):
            self.runtime.toggle(name)

    def toggle_current(self):
        if self.runtime.busy:
            self.runtime.stop()
        else:
            self._activate(self.settings.active_profile)

    def _button_toggle(self):
        if self.runtime.busy:
            self.runtime.stop()
        else:
            # Give users time to move the pointer off the start button.
            self.runtime.toggle(self.settings.active_profile, delay=2)

    def emergency_stop(self):
        self.ball.cancel_pending_click()
        self.runtime.stop()
        self._notice("已请求紧急停止" if self.runtime.busy else "已紧急停止")

    def _prepare(self, name):
        if not self.hotkeys.is_alive():
            raise RuntimeError("热键监听不可用，已阻止启动。请重启工具。")
        if self.settings.active_profile != name:
            self._select(name)
        actions = save_config(self.settings)[name]
        self._dirty = False
        self._notice()
        # Never send the first simulated key to our own focused editor.
        if self.isActiveWindow() and self.isVisible():
            self.collapse()
        return actions

    def _refresh_state(self):
        runtime = self.runtime
        if runtime.state in ("waiting", "starting") and runtime.name != self.settings.active_profile:
            self._select(runtime.name)
            return
        locked = runtime.busy or runtime.state == "waiting"
        for widget in self._controls:
            widget.setEnabled(not locked)
        self.delete_btn.setEnabled(not locked and len(self.settings.profiles) > 1)
        self.editor.setReadOnly(locked)
        self.delay.setReadOnly(locked)
        key = self.current.hotkey or self.settings.current_key
        self.toggle_btn.setText((" 停止" if locked else " 启动") + ("   " + self._compact(key) if key else ""))
        hint = "立即停止" if locked else "点击后预留 2 秒切换到目标窗口"
        self.toggle_btn.setToolTip(hint + (" · " + key if key else ""))
        self.toggle_btn.setIcon(icon("stop" if locked else "play", "#ffffff"))
        _, foreground, bg = STATES[runtime.state]
        self.status.setStyleSheet(
            f"color:{self.colors[foreground]};background:{self.colors[bg]};"
            "font-weight:600;font-size:13px;padding:6px 13px;border-radius:12px;")
        if runtime.message:
            self._notice(runtime.message, runtime.state == "error")
        elif runtime.state == "idle" and not self._dirty:
            self._notice()
        self._paint_status()

    def _paint_status(self):
        r, p = self.runtime, self.current
        duration = r.elapsed()
        self.status.setText("●  " + STATES[r.state][0] + ("   " + duration if r.state == "running" else ""))
        self.ball.set_status(r.state, p.name, p.hotkey or self.settings.current_key,
                             p.interval_ms, duration, r.message)

    def _tick(self):
        if not self._listener_failed and not self.hotkeys.is_alive():
            self._listener_failed = True
            self.runtime.stop("全局热键监听中断，已停止宏。请重启工具。")
        if self.runtime.state == "running":
            self._paint_status()

    def _save_position(self, x, y):
        self._position = (x, y)
        try:
            save_position(x, y)
        except OSError as exc:
            self._notice(f"无法保存悬浮球位置：{exc}", True)

    def collapse(self):
        if self._closing or self.ball.isVisible():
            return
        self._paint_status()
        self.ball.show_at(self._position)
        self.hide()

    def restore(self):
        self.ball.hide()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, self.runtime.busy)
        self.showNormal()
        self.raise_()
        if not self.runtime.busy:
            self.activateWindow()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self, self.collapse)
        super().changeEvent(event)

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return
        self._closing = True
        self.clock.stop()
        self.ball.hide()
        self.runtime.close()
        self.hotkeys.stop()
        event.accept()
        QApplication.quit()


def read_settings():
    try:
        return load_config()
    except (ValueError, OSError) as exc:
        target = config_path()
        message = (f"{exc}\n\n{target}\n\n要备份原文件并使用默认配置吗？"
                   "选择“否”将退出，不更改文件。")
        if QMessageBox.question(None, "无法读取配置", message,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return None
        backup = target.with_name(f"config-{datetime.now():%Y%m%d-%H%M%S-%f}.bak")
        shutil.copy2(target, backup)
        return default_settings()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MouseMacroTool")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setQuitOnLastWindowClosed(False)
    try:
        folder = config_path().parent
        folder.mkdir(parents=True, exist_ok=True)
        single = QLockFile(str(folder / "running.lock"))
        single.setStaleLockTime(0)
        if not single.tryLock(0):
            QMessageBox.information(None, APP_TITLE, "无法锁定配置目录。请检查工具是否已在运行。")
            return 1
        settings = read_settings()
        if settings is None:
            return 0
        window = MacroApp(settings=settings)
    except (OSError, RuntimeError, ValueError) as exc:
        QMessageBox.critical(None, "无法启动鼠标宏工具", str(exc))
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
