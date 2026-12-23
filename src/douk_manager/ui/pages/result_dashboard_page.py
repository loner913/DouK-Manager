"""Original account-page construction, with behavior owned by the window."""
from __future__ import annotations


from ..widgets.buttons import declare_button_role
from douk_manager.core.download_summary import AccountStatus
from douk_manager.ui.dialogs.master_persist_confirm import ContentSizedLabel
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QGroupBox
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLayout
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QTableView
from PySide6.QtWidgets import QTableWidget
from PySide6.QtWidgets import QTextEdit
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt

def build_result_dashboard_page(owner, *, account_model_factory, log_output_factory, status_label_factory) -> QWidget:
    scroll_area = QScrollArea()
    scroll_area.setObjectName("resultDashboardScrollArea")
    scroll_area.setWidgetResizable(True)
    scroll_area.setFrameShape(QFrame.Shape.NoFrame)
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    header = QHBoxLayout()
    header.addWidget(QLabel("任务"))
    owner.dashboard_task_selector = QComboBox()
    owner._mark_safe_widget(owner.dashboard_task_selector)
    # Let the selector shrink before the evidence column scrolls off screen.
    # The current task label below retains the complete template name.
    owner.dashboard_task_selector.setMinimumContentsLength(12)
    owner.dashboard_task_selector.setSizeAdjustPolicy(
        QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    owner.dashboard_task_selector.currentIndexChanged.connect(
        owner._dashboard_task_selected
    )
    header.addWidget(owner.dashboard_task_selector, 1)
    owner.dashboard_refresh_button = declare_button_role(QPushButton("刷新"), 'secondary')
    owner._mark_safe_widget(owner.dashboard_refresh_button)
    owner.dashboard_refresh_button.setToolTip("强制重新读取任务索引和当前任务日志")
    owner.dashboard_refresh_button.clicked.connect(
        lambda _checked=False: owner.refresh_result_dashboard(force_refresh=True)
    )
    header.addWidget(owner.dashboard_refresh_button)
    owner.dashboard_open_task_button = declare_button_role(QPushButton("打开任务日志"), 'secondary')
    owner._mark_safe_widget(owner.dashboard_open_task_button)
    owner.dashboard_open_task_button.clicked.connect(owner._open_dashboard_task_log)
    owner.dashboard_open_task_button.setEnabled(False)
    header.addWidget(owner.dashboard_open_task_button)
    owner.dashboard_native_selector = QComboBox()
    owner._mark_safe_widget(owner.dashboard_native_selector)
    owner.dashboard_native_selector.setMinimumContentsLength(12)
    owner.dashboard_native_selector.setSizeAdjustPolicy(
        QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    header.addWidget(owner.dashboard_native_selector)
    owner.dashboard_open_native_button = declare_button_role(QPushButton("打开原始日志"), 'secondary')
    owner._mark_safe_widget(owner.dashboard_open_native_button)
    owner.dashboard_open_native_button.clicked.connect(
        owner._open_dashboard_native_log
    )
    owner.dashboard_open_native_button.setEnabled(False)
    header.addWidget(owner.dashboard_open_native_button)
    layout.addLayout(header)

    owner.dashboard_message = QLabel("等待加载")
    owner.dashboard_message.setWordWrap(True)
    owner.dashboard_message.setObjectName("dashboardMessage")
    layout.addWidget(owner.dashboard_message)
    owner.dashboard_current_task = QLabel("当前显示：无")
    owner.dashboard_current_task.setTextInteractionFlags(Qt.TextSelectableByMouse)
    owner.dashboard_current_task.setWordWrap(True)
    layout.addWidget(owner.dashboard_current_task)

    metrics = QGridLayout()
    metric_names = (
        ("planned", "计划账号"),
        ("started", "实际开始"),
        ("complete", "完整性"),
        ("reliable", "可靠性"),
        ("anomaly", "附加异常"),
        ("unstarted", "未进入处理"),
    )
    owner.dashboard_metric_values: dict[str, QLabel] = {}
    for position, (key, title) in enumerate(metric_names):
        card = QFrame()
        card.setObjectName("dashboardMetric")
        card.setFrameShape(QFrame.Shape.StyledPanel)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(10, 6, 10, 6)
        card_layout.setSpacing(4)
        name_label = QLabel(title)
        name_label.setObjectName("dashboardMetricTitle")
        value_label = QLabel("—")
        value_label.setObjectName("dashboardMetricValue")
        value_label.setWordWrap(True)
        card_layout.addWidget(name_label)
        card_layout.addWidget(value_label)
        owner.dashboard_metric_values[key] = value_label
        metrics.addWidget(card, position // 3, position % 3)
    layout.addLayout(metrics)

    detail_layout = QHBoxLayout()
    distribution_box = QGroupBox("六类主状态分布")
    distribution_layout = QVBoxLayout(distribution_box)
    owner.dashboard_distribution = QTableWidget(len(AccountStatus), 3)
    owner.dashboard_distribution.setHorizontalHeaderLabels(
        ("主状态", "数量", "占实际开始")
    )
    owner.dashboard_distribution.setEditTriggers(
        QAbstractItemView.EditTrigger.NoEditTriggers
    )
    owner.dashboard_distribution.setSelectionMode(
        QAbstractItemView.SelectionMode.NoSelection
    )
    owner.dashboard_distribution.verticalHeader().setVisible(False)
    owner.dashboard_distribution.horizontalHeader().setStretchLastSection(True)
    owner.dashboard_distribution.setFixedHeight(210)
    distribution_layout.addWidget(owner.dashboard_distribution)
    detail_layout.addWidget(distribution_box, 1)

    integrity_box = QGroupBox("完整性与证据")
    integrity_layout = QVBoxLayout(integrity_box)
    owner.dashboard_integrity = ContentSizedLabel("尚未加载", height_owner=integrity_box)
    owner.dashboard_integrity.setAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
    )
    owner.dashboard_integrity.setWordWrap(True)
    owner.dashboard_integrity.setTextInteractionFlags(Qt.TextSelectableByMouse)
    integrity_layout.addWidget(owner.dashboard_integrity)
    detail_layout.addWidget(integrity_box, 1)
    layout.addLayout(detail_layout)

    account_box = QGroupBox("账号关注与定位")
    account_layout = QVBoxLayout(account_box)
    account_filters = QHBoxLayout()
    account_filters.addWidget(QLabel("显示"))
    owner.dashboard_account_scope = QComboBox()
    owner._mark_safe_widget(owner.dashboard_account_scope)
    owner.dashboard_account_scope.addItem("需关注", "attention")
    owner.dashboard_account_scope.addItem("全部账号", "all")
    for status in AccountStatus:
        owner.dashboard_account_scope.addItem(
            status_label_factory(status), f"status:{status.value}"
        )
    owner.dashboard_account_scope.addItem("前置异常", "status:pre_start_error")
    owner.dashboard_account_scope.addItem("未开始", "status:not_started")
    owner.dashboard_account_scope.addItem("完成但有异常记录", "anomaly")
    owner.dashboard_account_scope.setToolTip("默认仅显示需要核对或解释的账号")
    account_filters.addWidget(owner.dashboard_account_scope)
    owner.dashboard_clear_status_filter = declare_button_role(QPushButton("清除状态筛选"), 'secondary')
    owner._mark_safe_widget(owner.dashboard_clear_status_filter)
    owner.dashboard_clear_status_filter.clicked.connect(owner._clear_dashboard_status_filter)
    account_filters.addWidget(owner.dashboard_clear_status_filter)
    owner.dashboard_account_search = QLineEdit()
    owner._mark_safe_widget(owner.dashboard_account_search)
    owner.dashboard_account_search.setPlaceholderText("编号包含，如 17")
    owner.dashboard_account_search.setToolTip("按 A 编号包含匹配；17 可找到 A17、A117、A170 等，也可输入 A17。")
    owner.dashboard_account_search.setClearButtonEnabled(True)
    account_filters.addWidget(owner.dashboard_account_search)
    owner.dashboard_restore_order = declare_button_role(QPushButton("恢复默认顺序"), 'tertiary')
    owner._mark_safe_widget(owner.dashboard_restore_order)
    account_filters.addWidget(owner.dashboard_restore_order)
    owner.dashboard_open_home_button = declare_button_role(QPushButton("打开主页"), 'secondary')
    owner.dashboard_open_home_button.setToolTip(
        "从当前正式主档按选中 A 编号读取并打开主页。"
    )
    owner.dashboard_open_home_button.clicked.connect(owner._open_dashboard_profile)
    owner.dashboard_open_home_button.setEnabled(False)
    owner._homepage_buttons.append(owner.dashboard_open_home_button)
    account_filters.addWidget(owner.dashboard_open_home_button)
    owner.dashboard_account_summary = QLabel("显示 0 / 0；需关注 0；无法归类 未知")
    owner.dashboard_account_summary.setWordWrap(True)
    account_filters.addWidget(owner.dashboard_account_summary, 1)
    account_layout.addLayout(account_filters)

    owner._dashboard_account_model = account_model_factory(owner)
    owner.dashboard_account_table = QTableView()
    owner.dashboard_account_table.setModel(owner._dashboard_account_model)
    owner.dashboard_account_table.setEditTriggers(
        QAbstractItemView.EditTrigger.NoEditTriggers
    )
    owner.dashboard_account_table.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    owner.dashboard_account_table.setSelectionMode(
        QAbstractItemView.SelectionMode.SingleSelection
    )
    owner.dashboard_account_table.setVerticalScrollMode(
        QAbstractItemView.ScrollMode.ScrollPerPixel
    )
    owner.dashboard_account_table.setVerticalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    owner.dashboard_account_table.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    owner.dashboard_account_table.setWordWrap(False)
    owner.dashboard_account_table.verticalHeader().setVisible(False)
    owner.dashboard_account_table.verticalHeader().setDefaultSectionSize(24)
    owner.dashboard_account_table.horizontalHeader().setStretchLastSection(True)
    owner.dashboard_account_table.setFixedHeight(230)
    owner.dashboard_account_table.setToolTip(
        "内容超出时，将鼠标置于框内即可使用滚轮上下浏览。"
    )
    owner.dashboard_account_scope.currentIndexChanged.connect(
        owner._apply_dashboard_account_filter
    )
    owner.dashboard_account_search.textChanged.connect(
        owner._apply_dashboard_account_filter
    )
    owner.dashboard_account_table.selectionModel().selectionChanged.connect(
        owner._update_profile_button_states
    )
    from douk_manager.ui.table_sorting import TableSelectionDelegate, TableSortBinding
    owner.dashboard_account_table.setItemDelegate(TableSelectionDelegate(owner.dashboard_account_table))
    owner._dashboard_sort_binding = TableSortBinding(
        owner.dashboard_account_table, owner._dashboard_account_model,
        owner.dashboard_restore_order, owner._update_profile_button_states)
    owner.dashboard_account_table.horizontalHeader().setToolTip(
        "账号：编号升序起；异常附加：有异常在前。再次点击反向；其他列不排序。")
    account_layout.addWidget(owner.dashboard_account_table)
    layout.addWidget(account_box)

    owner.log_stats_group = QGroupBox("本次运行日志统计（只含统计量）")
    log_stats_layout = QVBoxLayout(owner.log_stats_group)
    owner.log_stats_expand_button = declare_button_role(QPushButton("展开日志统计"), 'secondary')
    owner.log_stats_expand_button.setCheckable(True)
    log_stats_layout.addWidget(owner.log_stats_expand_button)
    owner.log_stats_content = QWidget()
    log_stats_content_layout = QVBoxLayout(owner.log_stats_content)
    log_stats_content_layout.setContentsMargins(0, 0, 0, 0)
    from .diagnostic_session import Diagnostics
    owner.diagnostics = Diagnostics(owner, scroll_area)
    log_stats_content_layout.addWidget(owner.diagnostics.panel)
    log_stats_note = QLabel(
        "以下数字来自本次分析所选任务新增的引擎原生日志片段。\n"
        "a_bogus 与 x-secsdk-web-signature 次数相同属于正常，不代表签名降级；"
        "判断外挂签名是否生效只看后者。\n"
        "本报告不含 Cookie、Token、账号标识、作品标识、昵称、本地路径或 URL 查询串。"
    )
    log_stats_note.setWordWrap(True)
    log_stats_content_layout.addWidget(log_stats_note)
    owner.log_stats_auto_checkbox = QCheckBox(
        "任务完成后自动分析本次日志（默认关闭；大批量运行时会多占一会儿后台）"
    )
    owner.log_stats_auto_checkbox.setChecked(owner._log_stats_auto_enabled)
    owner.log_stats_auto_checkbox.toggled.connect(owner._save_log_stats_auto_enabled)
    log_stats_content_layout.addWidget(owner.log_stats_auto_checkbox)
    buttons = QHBoxLayout()
    owner.log_stats_current_button = declare_button_role(QPushButton("分析本次日志"), 'secondary')
    owner.log_stats_current_button.clicked.connect(owner._start_current_log_stats)
    owner.log_stats_current_button.setEnabled(False)
    buttons.addWidget(owner.log_stats_current_button)
    owner.log_stats_history_button = declare_button_role(QPushButton("分析该任务日志"), 'secondary')
    owner.log_stats_history_button.clicked.connect(owner._start_historical_log_stats)
    owner.log_stats_history_button.setEnabled(False)
    buttons.addWidget(owner.log_stats_history_button)
    owner.log_stats_cancel_button = declare_button_role(QPushButton("取消"), 'secondary')
    owner.log_stats_cancel_button.clicked.connect(owner._cancel_log_stats_task)
    owner.log_stats_cancel_button.setEnabled(False)
    buttons.addWidget(owner.log_stats_cancel_button)
    owner.log_stats_export_button = declare_button_role(QPushButton("导出中英文安全诊断报告"), 'secondary')
    owner.log_stats_export_button.clicked.connect(owner._start_log_stats_export)
    owner.log_stats_export_button.setEnabled(False)
    buttons.addWidget(owner.log_stats_export_button)
    log_stats_content_layout.addLayout(buttons)
    owner.log_stats_history_reason = QLabel("尚未选择可分析的历史任务。")
    owner.log_stats_history_reason.setWordWrap(True)
    log_stats_content_layout.addWidget(owner.log_stats_history_reason)
    owner.log_stats_result_context = QLabel("当前尚未显示日志统计结果。")
    owner.log_stats_result_context.setObjectName("logStatsResultContext")
    owner.log_stats_result_context.setProperty("stale", False)
    owner.log_stats_result_context.setWordWrap(True)
    log_stats_content_layout.addWidget(owner.log_stats_result_context)
    owner.log_stats_output = log_output_factory()
    owner.log_stats_output.setObjectName("logStatsOutput")
    owner.log_stats_output.setReadOnly(True)
    owner.log_stats_output.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
    owner.log_stats_output.setMinimumHeight(300)
    log_stats_content_layout.addWidget(owner.log_stats_output)
    owner.log_stats_self_check = QLabel("最近一次导出：尚未执行产物自检。")
    owner.log_stats_self_check.setWordWrap(True)
    log_stats_content_layout.addWidget(owner.log_stats_self_check)
    owner.log_stats_export_path = QLabel("")
    owner.log_stats_export_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    owner.log_stats_export_path.setWordWrap(True)
    log_stats_content_layout.addWidget(owner.log_stats_export_path)
    owner.log_stats_content.setVisible(False)
    owner.log_stats_expand_button.toggled.connect(owner.log_stats_content.setVisible)
    owner.log_stats_expand_button.toggled.connect(
        lambda checked: owner.log_stats_expand_button.setText(
            "收起日志统计" if checked else "展开日志统计"
        )
    )
    log_stats_layout.addWidget(owner.log_stats_content)
    layout.addWidget(owner.log_stats_group)
    scroll_area.setWidget(page)
    return scroll_area
