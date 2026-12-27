"""Construct the batch page with the original window-owned controls and actions."""
from __future__ import annotations

from ..widgets.buttons import declare_button_role
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from douk_manager.gui import MainWindow


def build_batch_generation_page(owner: MainWindow) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    label = QLabel(
        "按固定数量自动创建完整任务JSON。例如 A1-A1392 每批250，会生成 A1-A250、A251-A500 等独立任务。"
    )
    label.setWordWrap(True)
    layout.addWidget(label)
    box = QGroupBox("批次范围")
    form = QFormLayout(box)
    owner.batch_start = owner._spin(1, 100000, 1)
    owner.batch_end = owner._spin(1, 100000, 1392)
    owner.batch_size = owner._spin(1, 100000, 250)
    for spin in (owner.batch_start, owner.batch_end, owner.batch_size):
        spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    owner.batch_earliest_mode = owner._earliest_combo()
    owner.batch_earliest_value = QLineEdit()
    owner.batch_earliest_value.setPlaceholderText("正整数天数或 YYYY/MM/DD，例如 7 或 2026/11/16")
    owner.batch_earliest_value.setAccessibleName("批次最早日期值，正整数天数或 YYYY/MM/DD")
    form.addRow("开始编号 A", owner.batch_start)
    form.addRow("结束编号 A", owner.batch_end)
    form.addRow("每批账号数", owner.batch_size)
    form.addRow("earliest 处理", owner.batch_earliest_mode)
    form.addRow("earliest 值", owner.batch_earliest_value)
    layout.addWidget(box)
    button_row = QHBoxLayout()
    generate = declare_button_role(QPushButton("生成全部批次任务"), 'primary')
    generate.clicked.connect(owner._generate_batches)
    button_row.addWidget(generate)
    open_tasks = declare_button_role(QPushButton("打开任务目录"), 'secondary')
    open_tasks.clicked.connect(lambda: owner._open_path(owner.controller.paths.tasks))
    button_row.addWidget(open_tasks)
    button_row.addStretch()
    layout.addLayout(button_row)
    owner.batch_output = QTextEdit()
    owner.batch_output.setReadOnly(True)
    if hasattr(owner, "_preview_batch_dates"):
        for field in (owner.batch_start, owner.batch_end, owner.batch_size, owner.batch_earliest_value):
            field.editingFinished.connect(owner._preview_batch_dates)
        owner.batch_earliest_mode.activated.connect(owner._preview_batch_dates)
    layout.addWidget(owner.batch_output, 1)
    return page
