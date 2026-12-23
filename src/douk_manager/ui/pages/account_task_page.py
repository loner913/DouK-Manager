"""Original account-page construction, with behavior owned by the window."""
from __future__ import annotations


from ..widgets.buttons import declare_button_role
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QFormLayout
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QGroupBox
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QSpinBox
from PySide6.QtWidgets import QTextEdit
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt

def build_account_task_page(owner) -> QWidget:
    from douk_manager.ui.dialogs.master_persist_confirm import ContentSizedLabel

    page = QWidget()
    page.setProperty('accountTaskPage', True)
    layout = QVBoxLayout(page)
    help_label = QLabel(
        "支持 A1,A10-A99,A879 或 1,10-99,879。A编号始终对应主档数组位置，空URL不会导致重新编号。"
    )
    help_label.setWordWrap(True)
    layout.addWidget(help_label)
    form_box = QGroupBox("创建单个或混合账号任务")
    form = QFormLayout(form_box)
    form.setVerticalSpacing(6)
    owner.task_expression = QLineEdit("A1")
    owner.task_expression.setPlaceholderText("例如：A1,A10-A99,A879")
    owner.task_name = QLineEdit()
    owner.task_name.setPlaceholderText("可留空，将按账号范围自动命名")
    owner.task_quick_name_button = declare_button_role(QPushButton('生成快捷名称'), 'secondary')
    owner.task_quick_name_button.setObjectName('taskQuickName')
    owner.task_quick_name_button.clicked.connect(owner._generate_quick_task_name)
    name_field = QWidget()
    name_layout = QHBoxLayout(name_field)
    name_field.setMinimumHeight(40)
    name_layout.setContentsMargins(0, 0, 0, 0)
    name_layout.setSpacing(6)
    name_controls = name_layout
    name_controls.addWidget(owner.task_name, 1)
    name_controls.addWidget(owner.task_quick_name_button)
    owner.task_name_hint = ContentSizedLabel('按主档最大A编号、当前参考天数和点击当天生成，填入后可手动编辑。',
        form_box, height_owner=form_box)
    owner.task_name_hint.setObjectName('taskQuickNameHint')
    owner.task_name_hint.setWordWrap(True)
    owner.task_earliest_mode = owner._earliest_combo()
    owner.task_earliest_value = QLineEdit()
    owner.task_earliest_value.setPlaceholderText("正整数天数或 YYYY/MM/DD，例如 7 或 2026/11/16")
    owner.task_earliest_value.setAccessibleName("任务最早日期值，正整数天数或 YYYY/MM/DD")
    owner.task_date_error = ContentSizedLabel("", form_box, height_owner=form_box)
    owner.task_date_error.setObjectName("taskDateError")
    owner.task_date_error.setWordWrap(True)
    owner.task_date_error.setAccessibleName("最早日期校验提示")
    owner.task_date_error.hide()
    owner.task_earliest_value.textChanged.connect(owner.task_date_error.hide)
    owner.task_earliest_mode.currentIndexChanged.connect(owner.task_date_error.hide)
    owner.task_smart_private = QCheckBox("智能跳过近期有明确私密提示的账号")
    owner.task_smart_private.setToolTip(
        "扫描最近有效期内全部可解析任务日志，只跳过日志中明确记为“私密账号”的 "
        "A 编号；旧日志未列出的账号及错误/中断/未开始状态不会被猜测。创建前会预览"
        "跳过名单，可强制包含全部账号。"
    )
    owner.task_private_days = owner._spin(1, 3650, 3)
    owner.task_private_days.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    owner.task_private_days.setToolTip(
        "参考期限：扫描最近 N 天内的全部可解析下载任务日志。例如 3、7、15；"
        "若之后出现明确正常结果，账号会重新纳入。"
    )
    owner.task_pause_console = QCheckBox(
        "下载结束后保留黑框，查看统计后按任意键关闭"
    )
    owner.task_pause_console.setChecked(True)
    owner.task_pause_console.setToolTip(
        "当前任务完成后保留下载引擎黑框，需按任意键才会进入后续流程；"
        "会影响暂停队列和完成后关机倒计时。完全无人值守时请取消勾选。"
    )
    owner.task_pause_console.stateChanged.connect(
        lambda state: owner._result_view_option_changed("task", state)
    )
    form.addRow("账号表达式", owner.task_expression)
    form.addRow("任务名称", name_field)
    form.addRow("", owner.task_name_hint)
    form.addRow("earliest 处理", owner.task_earliest_mode)
    form.addRow("earliest 值", owner.task_earliest_value)
    form.addRow("", owner.task_date_error)
    form.addRow("私密账号智能跳过", owner.task_smart_private)
    form.addRow("私密参考期限（天）", owner.task_private_days)
    form.addRow("结果查看", owner.task_pause_console)
    layout.addWidget(form_box)
    buttons = QHBoxLayout()
    owner.task_form_buttons: list[QPushButton] = []
    for text, callback, role in (
        ("预览", owner._preview_task, 'secondary'),
        ("只创建任务模板", owner._create_task_template, 'secondary'),
        ("创建并设为正式 settings.json", owner._create_and_activate_task, 'secondary'),
        ("创建、激活并开始下载", owner._create_activate_start, 'primary'),
    ):
        button = declare_button_role(QPushButton(text), role)
        button.clicked.connect(callback)
        owner.task_form_buttons.append(button)
        if text == "预览":
            owner.task_preview_button = button
        buttons.addWidget(button)
    layout.addLayout(buttons)
    owner._master_earliest_preview = None
    owner._master_earliest_task_id = None
    owner.master_earliest_card = QWidget()
    owner.master_earliest_card.setObjectName('masterEarliestCard')
    master = QVBoxLayout(owner.master_earliest_card)
    master.setContentsMargins(0, 0, 0, 0)
    master.setSpacing(8)
    description = QLabel('独立修改主档账号的下载起始限制，无需创建任务模板。')
    description.setWordWrap(True)
    description.setObjectName('masterEarliestHelp')
    master.addWidget(description)
    owner.master_expression = QLineEdit('A1')
    owner.master_expression.setPlaceholderText('例如：A1,A10-A99,A879')
    owner.master_earliest_mode = owner._earliest_combo()
    owner.master_earliest_value = QLineEdit()
    owner.master_earliest_value.setPlaceholderText('如 7 或 2026/11/16')
    owner.master_earliest_value.setAccessibleName("主档最早日期值，正整数天数或 YYYY/MM/DD")
    fields = QGridLayout()
    for column, (label, control) in enumerate((
        ('账号表达式', owner.master_expression), ('earliest 处理', owner.master_earliest_mode),
        ('earliest 值', owner.master_earliest_value),
    )):
        heading = QLabel(label)
        heading.setBuddy(control)
        fields.addWidget(heading, 0, column)
        control.setMinimumWidth(0)
        fields.addWidget(control, 1, column)
        fields.setColumnStretch(column, 2 if column == 0 else 1)
    master.addLayout(fields)
    owner.master_earliest_summary = ContentSizedLabel('尚未预览影响面。',
        owner.master_earliest_card, height_owner=owner.master_earliest_card)
    owner.master_earliest_summary.setObjectName('masterEarliestSummary')
    owner.master_earliest_summary.setWordWrap(True)
    owner.master_earliest_summary.setTextFormat(Qt.TextFormat.PlainText)
    owner.master_earliest_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    master.addWidget(owner.master_earliest_summary)
    master_actions = QHBoxLayout()
    owner.master_preview_button = declare_button_role(QPushButton('预览影响面'), 'secondary')
    owner.master_preview_button.clicked.connect(owner._preview_master_earliest)
    owner.master_persist_button = declare_button_role(QPushButton('写入主档'), 'secondary')
    owner.master_persist_button.setObjectName('modernMasterPersist')
    owner.master_persist_button.setProperty('legacyRole', 'protected')
    owner.master_persist_button.clicked.connect(owner._persist_master_earliest)
    owner.master_persist_button.setEnabled(False)
    master_actions.addWidget(owner.master_preview_button)
    master_actions.addWidget(owner.master_persist_button)
    master_actions.addStretch(1)
    master.addLayout(master_actions)
    scope_hint = QLabel('只改主档。当前生效的 settings.json 不变，需重新激活模板才会生效。')
    scope_hint.setObjectName('masterEarliestScope')
    scope_hint.setWordWrap(True)
    master.addWidget(scope_hint)
    for field in (owner.master_expression, owner.master_earliest_value):
        field.textChanged.connect(owner._master_earliest_input_changed)
    owner.master_earliest_mode.currentIndexChanged.connect(owner._master_earliest_input_changed)
    owner.master_earliest_value.setEnabled(False)
    owner.task_private_days.valueChanged.connect(
        lambda _value: owner.task_name_hint.setText('参考期限已变化，再次点击“生成快捷名称”更新；已输入名称保留。')
    )
    layout.addWidget(owner.master_earliest_card)
    owner.task_output = QTextEdit()
    owner.task_output.setReadOnly(True)
    layout.addWidget(owner.task_output, 1)
    return page
