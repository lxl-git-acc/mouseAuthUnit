"""In-place action reference for the sequence editor."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

from profiles import MODES
from widgets import button, column, label, row


_EXAMPLES = (
    ("按键", "space", "按下并松开空格键，也可用字母、数字或功能键"),
    ("组合键", "ctrl+c", "同时按下多个键，按相反顺序松开"),
    ("持续按住", "hold:w", "从这一行开始按住 W，直到序列结束或停止"),
    ("等待", "wait:500", "等待 500 毫秒。前一个动作的间隔仍然生效。"),
    ("输入文本", "text:你好", "输入冒号后的文字，最多 1000 个字符"),
)

_DESCRIPTIONS = {
    "once": "按一次执行一轮，长按不会连发。组合热键会等待修饰键松开。",
    "repeat": "按住热键时反复执行序列，松开主键就停止，包括正在进行的等待。",
    "hold": "按下热键时按住指定键，松开时释放。只填写一个键或一组组合键。",
    "toggle": "松开热键后开始循环，再按一次停止。切换序列时先释放旧序列的按键。",
}


class ActionReference(QFrame):
    insert_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("reference")
        self.setFixedWidth(216)
        self.setAccessibleName("动作参考")
        layout = column(self, (8, 8, 8, 8), 6)
        tabs = row(gap=4)
        layout.addLayout(tabs)
        self.examples_tab = button("动作语法", lambda: self._show_modes(False), "section")
        self.modes_tab = button("模式说明", lambda: self._show_modes(True), "section")
        for tab in (self.examples_tab, self.modes_tab):
            tab.setCheckable(True)
            tabs.addWidget(tab, 1)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll)
        page = QWidget()
        self.scroll.setWidget(page)
        content = column(page, gap=0)
        self.examples = QWidget()
        entries = column(self.examples, gap=1)
        self.caption = label("", "refNote")
        entries.addWidget(self.caption)
        self.buttons = {}
        self.key_ids = {"space", "ctrl+c"}
        for title, code, description in _EXAMPLES:
            item = button("", lambda _=False, s=code: self.insert_requested.emit(s),
                          "snippet", tip=description)
            item.setAccessibleName(f"{title}，{code}")
            parts = row(item, (8, 0, 8, 0), 4)
            parts.addWidget(label(title, "refName"))
            parts.addStretch()
            parts.addWidget(label(code, "refCode"))
            item.setMaximumHeight(32)
            entries.addWidget(item, 1)
            self.buttons[code] = item
        self.mouse_row = QWidget()
        mouse = row(self.mouse_row, (6, 2, 2, 2), 4)
        mouse.addWidget(label("鼠标", "refName"))
        mouse.addStretch()
        for name, code in (("左键", "mouse:left"), ("中键", "mouse:middle"), ("右键", "mouse:right")):
            item = button(name, lambda _=False, s=code: self.insert_requested.emit(s),
                          "mouseKey", tip=f"{code} · 在指针位置单击{name}")
            self.buttons[code] = item
            mouse.addWidget(item)
        entries.addWidget(self.mouse_row)
        self.note = label("", "refNote")
        self.note.setWordWrap(True)
        entries.addWidget(self.note)
        entries.addStretch()
        content.addWidget(self.examples, 1)
        self.modes = QWidget()
        descriptions = column(self.modes, (6, 6, 6, 4), 5)
        for mode, name in MODES.items():
            descriptions.addWidget(label(name, "label"))
            text = label(_DESCRIPTIONS[mode], "refDetail")
            text.setWordWrap(True)
            descriptions.addWidget(text)
        content.addWidget(self.modes)
        content.addStretch()
        self._show_modes(False)

    def set_mode(self, mode):
        mapping = mode == "hold"
        self.caption.setText("点击替换映射，可撤销" if mapping else "点击插入动作，Ctrl+Z 撤销")
        for code, item in self.buttons.items():
            item.setVisible(not mapping or code in self.key_ids)
        self.mouse_row.setVisible(not mapping)
        self.note.setText(
            "只需一个键或组合键，如 v 或 ctrl+v。松开热键时自动释放。"
            if mapping else "每行一个动作，# 开头为注释。\n动作间隔与等待时间会累加。"
        )

    def _show_modes(self, show_modes):
        self.examples_tab.setChecked(not show_modes)
        self.modes_tab.setChecked(show_modes)
        self.examples.setVisible(not show_modes)
        self.modes.setVisible(show_modes)
        self.scroll.verticalScrollBar().setValue(0)
