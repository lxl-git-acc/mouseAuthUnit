"""MouseMacroTool — Windows macro editor and application entry point."""

from __future__ import annotations

import shutil
import sys
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QEvent, QLockFile, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QMessageBox, QScrollArea, QSizeGrip,
    QSizePolicy, QSpinBox, QWidget,
)

from dialogs import CaptureDialog, Preferences, ProfileNameDialog, assign_key
from floating import FloatingBall
from hotkeys import HotkeyManager, probe_hotkey
from input_controller import InputController
from macro_core import parse_sequence
from profiles import (
    MODES, Profile, bindings, config_path, default_settings, load_config, load_position,
    next_hotkey, save_config, save_position,
)
from runtime import Runtime
from reference import ActionReference
from widgets import (
    ActionEditor, ChoiceBox, IntervalBox, ProfileButton, StatusText, TitleBar, button, column, icon, label, palette,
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
    released = Signal(str)
    captured = Signal(object)

    def __init__(self, *, manager_factory=HotkeyManager, controller=None, settings=None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(icon("logo", "#ffffff", 64))
        self.setMinimumSize(798, 535)
        screen = self.screen().availableGeometry()
        self.resize(min(980, screen.width() - 24), min(644, screen.height() - 24))
        self.settings = settings if settings is not None else load_config()
        self._closing = False
        self._dirty = False
        self._plans = {}
        self._saved_active = ""
        self._was_running = False
        self._loading = True
        self._listener_failed = False
        self._last_notice = ""
        self._notice_error = False
        self._position = load_position()
        self.triggered.connect(self._on_trigger, Qt.ConnectionType.QueuedConnection)
        self.captured.connect(self._on_capture, Qt.ConnectionType.QueuedConnection)
        self.hotkeys = manager_factory(self.triggered.emit, self.captured.emit)
        self.hotkeys.on_release = self.released.emit
        self.runtime = Runtime(controller or InputController(), self._ready, self._prepare)
        self.released.connect(self.runtime.release, Qt.ConnectionType.QueuedConnection)
        self.runtime.changed.connect(self._refresh_state)
        self.ball = FloatingBall()
        self.ball.restore_requested.connect(self.restore)
        self.ball.toggle_requested.connect(self.toggle_current)
        self.ball.profile_requested.connect(self._activate)
        self.ball.panic_requested.connect(self.emergency_stop)
        self.ball.quit_requested.connect(self.close)
        self.ball.position_changed.connect(self._save_position)
        self._build()
        self._lint_timer = QTimer(self, interval=220, singleShot=True)
        self._lint_timer.timeout.connect(self._check_sequence)
        self.save_shortcut = QShortcut(QKeySequence("Ctrl+S"), self)
        self.save_shortcut.setAutoRepeat(False)
        self.save_shortcut.activated.connect(self.save_btn.click)
        self.dismiss_help = QShortcut(QKeySequence("Esc"), self)
        self.dismiss_help.setEnabled(False)
        self.dismiss_help.activated.connect(self._help)
        self._apply_theme()
        self._select(self.settings.active_profile, sync_bindings=True)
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
        head = row(bar, (20, 11, 12, 11), 8)
        logo = label()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        head.addWidget(logo)
        head.addWidget(label(APP_TITLE, "brand"))
        head.addStretch()
        self.preferences = button(" 设置", self._preferences, "tool", "settings", "设置 · 全局热键、悬浮球与主题")
        head.addWidget(self.preferences)
        self.collapse_btn = button(" 收为悬浮球", self.collapse, "float", "orb")
        head.addWidget(self.collapse_btn)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedSize(1, 20)
        head.addSpacing(4)
        head.addWidget(divider)
        head.addWidget(button("", self.collapse, "flat", "minus", "最小化为悬浮球"))
        head.addWidget(button("", self.close, "exit", "close", "退出并停止宏"))
        body.addWidget(bar)

        content = row(gap=0)
        body.addLayout(content, 1)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(240)
        content.addWidget(side)
        sidebar = column(side, (12, 20, 12, 20), 12)
        top = row(margins=(8, 0, 4, 0), gap=3)
        top.addWidget(label("本地配置", "sectionTitle"))
        self.total = label("", "itemCount")
        top.addWidget(self.total)
        top.addStretch()
        self.mode = button("", self._preferences, "hint", "", "设置热键响应方式")
        top.addWidget(self.mode)
        sidebar.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        items = QWidget()
        self.items = column(items, gap=5)
        self.items.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(items)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._reveal)
        sidebar.addWidget(self.scroll, 1)
        actions = row(gap=8)
        self.new_btn = button(" 新建配置", self._new, "", "plus")
        self.copy_btn = button(" 复制", self._copy, "", "copy", "复制当前配置，保留动作和模式，热键留空")
        actions.addWidget(self.new_btn, 1)
        actions.addWidget(self.copy_btn)
        sidebar.addLayout(actions)

        form = column(margins=(24, 18, 24, 20), gap=16)
        content.addLayout(form, 1)
        heading = row(gap=5)
        self.title = label("", "title")
        self.title.setMinimumWidth(30)
        self.title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.rename_btn = button("", self._rename, "flat", "edit", "重命名")
        self.delete_btn = button("", self._delete, "exit", "trash", "删除配置")
        heading.addWidget(self.title)
        heading.addWidget(self.rename_btn)
        heading.addWidget(self.delete_btn)
        heading.addStretch()
        self.status = label()
        heading.addWidget(self.status)
        form.addLayout(heading)

        fields = row(gap=12)
        self.binding = button("未绑定", self._bind, "binding", "key", "点击重新录入或解除绑定")
        self.binding.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.execution_mode = ChoiceBox()
        self.execution_mode.setAccessibleName("执行模式")
        self.execution_mode.addItems(list(MODES.values()))
        self.execution_mode.currentIndexChanged.connect(self._edited)
        self.delay = IntervalBox()
        self.delay.setRange(0, 3_600_000)
        self.delay.setSingleStep(10)
        self.delay.setSuffix("  ms")
        self.delay.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.delay.setAccessibleName("动作间隔（毫秒）")
        self.delay.valueChanged.connect(self._edited)
        for title, field in (("触发热键", self.binding), ("执行模式", self.execution_mode),
                             ("动作间隔", self.delay)):
            group = column(gap=6)
            field.setFixedHeight(40)
            group.addWidget(label(title, "label"))
            group.addWidget(field)
            fields.addLayout(group, 1)
        form.addLayout(fields)

        area = column(gap=6)
        line = row(gap=6)
        line.addWidget(label("动作序列", "sectionTitle"))
        self.count = label("", "itemCount")
        line.addWidget(self.count)
        line.addStretch()
        self.undo_btn = button("", self._undo, "flat", "undo", "撤销编辑  Ctrl+Z")
        self.redo_btn = button("", self._redo, "flat", "redo", "重做编辑  Ctrl+Y")
        line.addWidget(self.undo_btn)
        line.addWidget(self.redo_btn)
        self.help = button(" 语法参考", self._help, "referenceToggle", "book", "展开动作参考并插入示例")
        self.help.setCheckable(True)
        line.addWidget(self.help)
        area.addLayout(line)
        box = QFrame()
        box.setObjectName("editor")
        inside = column(box, (1, 6, 1, 2), 3)
        self.editor = ActionEditor()
        self.editor.textChanged.connect(self._edited)
        self.editor.undoAvailable.connect(self._update_history)
        self.editor.redoAvailable.connect(self._update_history)
        inside.addWidget(self.editor, 1)
        codefoot = QFrame()
        codefoot.setObjectName("codefoot")
        notes = row(codefoot, (12, 9, 12, 9))
        self.repeat_icon = label()
        notes.addWidget(self.repeat_icon)
        self.mode_hint = StatusText()
        self.mode_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        notes.addWidget(self.mode_hint, 1)
        self.line_info = label("", "muted")
        self.editor.cursorPositionChanged.connect(self._cursor_moved)
        notes.addWidget(self.line_info)
        inside.addWidget(codefoot)
        editing = row(gap=10)
        editing.addWidget(box, 1)
        self.reference = ActionReference()
        self.reference.insert_requested.connect(self._insert_example)
        self.reference.hide()
        editing.addWidget(self.reference)
        area.addLayout(editing, 1)
        form.addLayout(area, 1)

        bottom = QFrame()
        bottom.setObjectName("footer")
        foot = row(bottom, (20, 14, 6, 14), 12)
        self.save_btn = button(" 保存全部", self._save, "", "save", "保存全部配置  Ctrl+S")
        foot.addWidget(self.save_btn)
        self.notice = StatusText()
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        foot.addWidget(self.notice, 1)
        self.panic_btn = button("紧急停止", self.emergency_stop, "panic", "pause")
        self.toggle_btn = button("启动", self._button_toggle, "primary", "play")
        for btn in (self.save_btn, self.panic_btn, self.toggle_btn):
            btn.setFixedHeight(40)
        foot.addWidget(self.panic_btn)
        foot.addWidget(self.toggle_btn)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignBottom)
        body.addWidget(bottom)
        self._controls = [self.new_btn, self.copy_btn, self.rename_btn, self.delete_btn,
                          self.binding, self.execution_mode,
                          self.preferences, self.mode, self.save_btn, self.scroll]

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
        self._style_status()
        self._notice(self._last_notice, self._notice_error)
        self._check_sequence()

    def _notice(self, text="", error=False):
        self._last_notice = text
        self._notice_error = error
        color = self.colors["red" if error else "amber" if self._dirty else "muted"]
        self.notice.setStyleSheet(f"color:{color}")
        self.notice.show_message(text or ("有未保存的修改" if self._dirty else ""))

    def _elide(self):
        width = max(self.width()-565, 150)
        name = self.settings.active_profile
        self.title.setText(self.title.fontMetrics().elidedText(name, Qt.ElideRight, width))
        self.title.setToolTip(name)
        key = self.current.hotkey
        display = self.binding.fontMetrics().elidedText(
            self._compact(key) or "点击录入", Qt.ElideMiddle, max(60, self.binding.width()-61))
        self.binding.setText("  " + display)
        tip = f"{key} · 点击更换或解除绑定" if key else "点击录入热键"
        self.binding.setToolTip(tip)
        self.binding.setAccessibleName(tip)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "notice"):
            self._elide()

    def _sync_bindings(self):
        s = self.settings
        commands = bindings(s)
        self.hotkeys.update(commands, s.exclusive)
        local_save = "Ctrl+S" not in commands.values()
        self.save_shortcut.setEnabled(local_save)
        self.save_btn.setToolTip("保存全部配置" + ("  Ctrl+S" if local_save else ""))
        self.save_btn.setAccessibleName(self.save_btn.toolTip())
        self.ball.configure([(p.name, p.hotkey) for p in s.profiles],
                            s.panic_key, s.click_toggle, self.dark)
        self.ball.apply_settings(s)
        self.panic_btn.setText(" 急停    " + self._compact(s.panic_key))
        self.panic_btn.setToolTip("紧急停止  " + s.panic_key)
        self.mode.setText("独占模式" if s.exclusive else "共享模式")
        self.collapse_btn.setToolTip("收起或展开主窗口" + (f"  {s.float_key}" if s.float_key else ""))
        self._rebuild_sidebar()

    @staticmethod
    def _compact(key):
        if len(key) <= 16:
            return key
        return (key.replace("Ctrl+", "C+").replace("Alt+", "A+").replace("Shift+", "S+")
                .replace("PrintScreen", "PrtSc").replace("ScrollLock", "ScrLk"))

    def _rebuild_sidebar(self):
        while self.items.count():
            old = self.items.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.total.setText(f"{len(self.settings.profiles)} 组")
        self._profile_items = {}
        for profile in self.settings.profiles:
            active = profile.name == self.settings.active_profile
            item = ProfileButton(profile, active, self.colors)
            self._profile_items[profile.name] = item
            item.clicked.connect(lambda _=False, name=profile.name: self._choose_profile(name))
            self.items.addWidget(item)
            if active:
                self._selected = item
        QTimer.singleShot(0, self, self._reveal)

    def _reveal(self):
        if self.isVisible() and self._selected.isVisible():
            self.scroll.ensureWidgetVisible(self._selected, 0, 6)

    def _choose_profile(self, name):
        if name == self.settings.active_profile:
            self.editor.setFocus()
        else:
            self._select(name)

    def _select(self, name, *, sync_bindings=False):
        self.settings.active_profile = name
        p = self.current
        self._loading = True
        self.execution_mode.setCurrentIndex(tuple(MODES).index(p.mode))
        self.delay.setValue(p.interval_ms)
        self.editor.setPlainText(p.sequence)
        self._loading = False
        self._update_count()
        self._cursor_moved()
        self._lint_timer.stop()
        self._check_sequence()
        if sync_bindings:
            self._sync_bindings()
        else:
            self._selected.selected = False
            self._selected.update()
            self._selected = self._profile_items[name]
            self._selected.selected = True
            self._selected.update()
            self._reveal()
        self._elide()
        self._refresh_state()

    def _update_count(self):
        count = sum(1 for s in self.current.sequence.splitlines() if s.strip() and not s.lstrip().startswith("#"))
        self.count.setText(f"{count} 个动作")

    def _cursor_moved(self):
        self.line_info.setText(f"第 {self.editor.textCursor().blockNumber() + 1} 行")

    def _update_history(self):
        doc = self.editor.document()
        self.undo_btn.setEnabled(not self.runtime.busy and doc.isUndoAvailable())
        self.redo_btn.setEnabled(not self.runtime.busy and doc.isRedoAvailable())

    def _undo(self):
        self.editor.undo()
        self.editor.setFocus()

    def _redo(self):
        self.editor.redo()
        self.editor.setFocus()

    def _check_sequence(self):
        mode = self.current.mode
        glyph, note = {
            "once": ("play", "执行一轮后自动停止"),
            "repeat": ("repeat", "按住热键循环，松开即停"),
            "hold": ("hold", "按下时映射，松开时释放"),
            "toggle": ("loop", "松开热键后循环，再按一次停止"),
        }[mode]
        tone = "muted"
        try:
            actions = parse_sequence(self.current.sequence)
            if mode == "hold" and (len(actions) != 1 or actions[0].kind != "key"):
                raise ValueError("按住映射只需一个按键或组合键，如 v 或 ctrl+v")
        except ValueError as exc:
            glyph, note, tone = "alert", str(exc), "red"
        self.mode_hint.setStyleSheet(f"color:{self.colors[tone]};font-size:12px;")
        self.mode_hint.show_message(note)
        self.repeat_icon.setPixmap(icon(glyph, self.colors[tone]).pixmap(16, 16))

    def _edited(self):
        if self._loading or self.runtime.busy:
            return
        mode = tuple(MODES)[self.execution_mode.currentIndex()]
        p = self.current
        if (p.interval_ms, p.sequence, p.mode) == (self.delay.value(), self.editor.toPlainText(), mode):
            return
        changed_mode = p.mode != mode
        p.interval_ms, p.sequence, p.mode = self.delay.value(), self.editor.toPlainText(), mode
        self._update_count()
        self._changed()
        self._lint_timer.start()
        if changed_mode:
            self._selected.update()
            self._check_sequence()
            self._refresh_state()

    def _changed(self):
        self._dirty = True
        self._plans.clear()
        if self.runtime.state == "error":
            self.runtime.stop()
        self._notice("有未保存的修改")

    def _prompt(self, title, initial=""):
        dialog = ProfileNameDialog(self, title, initial)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        name = dialog.field.text().strip()
        dialog.deleteLater()
        return name if accepted else None

    def _new(self):
        name = self._prompt("新建配置")
        if name:
            self.settings.profiles.append(Profile(name, next_hotkey(self.settings), mode="once"))
            self._changed()
            self._select(name, sync_bindings=True)
            self._check_conflicts()

    def _copy(self):
        source = self.current
        names = {p.name for p in self.settings.profiles}
        base = name = source.name + " 副本"
        number = 2
        while name in names:
            name = f"{base} {number}"
            number += 1
        self.settings.profiles.append(replace(source, name=name, hotkey=""))
        self._changed()
        self._select(name, sync_bindings=True)

    def _rename(self):
        name = self._prompt("重命名配置", self.current.name)
        if name:
            self.current.name = name
            self.settings.active_profile = name
            self._elide()
            self._sync_bindings()
            self._changed()

    def _delete(self):
        if len(self.settings.profiles) <= 1:
            return
        confirm = QMessageBox(self)
        confirm.setWindowTitle("删除配置")
        confirm.setTextFormat(Qt.PlainText)
        confirm.setText(f"确定删除“{self.current.name}”吗？")
        confirm.setInformativeText("保存全部后，删除将生效。")
        cancel = confirm.addButton("取消", QMessageBox.RejectRole)
        remove = confirm.addButton("删除", QMessageBox.DestructiveRole)
        remove.setObjectName("panic")
        confirm.setDefaultButton(cancel)
        confirm.exec()
        confirm.deleteLater()
        if confirm.clickedButton() == remove:
            index = self.settings.profiles.index(self.current)
            self.settings.profiles.remove(self.current)
            sibling = self.settings.profiles[min(index, len(self.settings.profiles)-1)]
            self._select(sibling.name, sync_bindings=True)
            self._changed()

    def _bind(self):
        if assign_key(self, self.hotkeys, self.settings, self.current, "hotkey", "配置触发热键"):
            self._sync_bindings()
            self._elide()
            self._changed()
            self._refresh_state()

    def _preferences(self):
        dlg = Preferences(self, self.hotkeys, self.settings)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        dlg.deleteLater()
        if accepted:
            try:
                self._persist(dlg.settings)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法保存设置", str(exc))
                return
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
        opened = self.reference.isHidden()
        self.reference.setVisible(opened)
        self.dismiss_help.setEnabled(opened)
        self.help.setChecked(opened)
        self.help.setText(" 收起参考" if opened else " 语法参考")
        self.help.setToolTip("收起参考  Esc" if opened else "展开动作参考并插入示例")
        self.help.setAccessibleName(self.help.toolTip())
        self.editor.setFocus()

    def _insert_example(self, code):
        if not self.runtime.busy:
            self.editor.insert_example(code, mapping=self.current.mode == "hold")

    def _persist(self, settings):
        self._plans = save_config(settings)
        self._saved_active = settings.active_profile
        self.settings = settings
        self._dirty = False

    def _save(self):
        try:
            self._persist(self.settings)
        except (ValueError, OSError) as exc:
            self._notice(str(exc), True)
            return False
        self._notice("全部配置已保存")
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
            self._activate(self.settings.active_profile, trigger=command)
        elif command.startswith("profile:"):
            self._activate(command[8:], trigger=command)

    def _ready(self):
        # A single shot waits for modifiers only. Legacy toggles still wait
        # for their own trigger, even when another side button is held.
        command = self.runtime.trigger if self.runtime.mode == "toggle" else ""
        return self.hotkeys.released(command)

    def _activate(self, name, *, trigger="", delay=0.0):
        profile = next((p for p in self.settings.profiles if p.name == name), None)
        if self._closing or profile is None:
            return
        if trigger and profile.mode == "hold":
            self.runtime.hold(name, trigger)
            return
        # Buttons and menus have no matching global key-up. Never latch a hold.
        mode = profile.mode if trigger or profile.mode == "toggle" else "once"
        self.runtime.toggle(name, delay=delay, mode=mode, trigger=trigger)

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
            self._activate(self.settings.active_profile, delay=2)

    def emergency_stop(self):
        self.ball.cancel_pending_click()
        self.runtime.stop()
        if self.runtime.state != "error":
            self._notice("已请求紧急停止" if self.runtime.busy else "已紧急停止")

    def _prepare(self, name):
        if not self.hotkeys.is_alive():
            raise RuntimeError("热键监听不可用，已阻止启动。请重启工具。")
        if not self._plans or self._saved_active != self.settings.active_profile:
            self._persist(self.settings)
        self._notice()
        # Never send the first simulated key to our own focused editor.
        if self.isActiveWindow() and self.isVisible():
            self.collapse()
        return self._plans[name]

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
        mode = self.current.mode
        self.delay.setEnabled(mode != "hold")
        self._update_history()
        self.reference.set_mode(mode)
        self.reference.examples.setEnabled(not locked)
        key = self.current.hotkey or self.settings.current_key
        start = " 启动" if mode == "toggle" else " 执行一次"
        self.toggle_btn.setText((" 停止" if locked else start) + ("   " + self._compact(key) if key else ""))
        hint = "立即停止全部操作" if locked else "点击后预留 2 秒切换到目标窗口"
        self.toggle_btn.setToolTip(hint + (" · " + key if key else ""))
        self.toggle_btn.setIcon(icon("stop" if locked else "play", "#ffffff"))
        self._style_status()
        if runtime.message:
            self._notice(runtime.message, runtime.state == "error")
        elif runtime.state == "idle" and not self._dirty:
            self._notice()
        running = runtime.display_state == "running"
        if self._was_running != running:
            self._was_running = running
            if self.settings.sound:
                self._play_sound(running)
        self._paint_status()

    def _style_status(self):
        _, foreground, bg = STATES[self.runtime.display_state]
        self.status.setStyleSheet(
            f"color:{self.colors[foreground]};background:{self.colors[bg]};"
            "font-weight:600;font-size:13px;padding:6px 13px;border-radius:12px;")

    @staticmethod
    def _play_sound(running):
        try:
            import winsound
            winsound.PlaySound("SystemAsterisk" if running else "SystemExclamation",
                               winsound.SND_ALIAS | winsound.SND_ASYNC)
        except (ImportError, RuntimeError):
            pass  # The system sound scheme can be disabled.

    def _paint_status(self):
        r, p = self.runtime, self.current
        if r.active_mapping:
            p = next(profile for profile in self.settings.profiles if profile.name == r.active_mapping)
        state = r.display_state
        duration = r.elapsed()
        self.status.setText("●  " + STATES[state][0] + ("   " + duration if state == "running" else ""))
        self.ball.set_status(state, p.name, p.hotkey or self.settings.current_key,
                             p.interval_ms, duration, r.message, MODES[p.mode])

    def _tick(self):
        if not self._listener_failed and not self.hotkeys.is_alive():
            self._listener_failed = True
            self.runtime.stop("全局热键监听中断，已停止宏。请重启工具。")
            if self.settings.ball_passthrough and self.ball.isVisible():
                self.restore()
        if self.runtime.display_state == "running":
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
        if self._listener_failed and self.settings.ball_passthrough:
            self.showNormal()
            self._notice("热键监听已中断，无法收为穿透悬浮球。请重启工具。", True)
            return
        self._paint_status()
        self.ball.show_at(self._position)
        self.hide()

    def restore(self):
        self.ball.hide()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, self.runtime.busy)
        self.showNormal()
        self._reveal()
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
        try:
            self.runtime.close()
        except RuntimeError as exc:
            QMessageBox.warning(self, "释放按键失败", str(exc))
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
