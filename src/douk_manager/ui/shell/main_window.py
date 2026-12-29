"""Modern application shell that preserves the complete V0.1.6 GUI implementation.

The migration strategy is intentionally conservative: the legacy ``QTabWidget`` and
all of its already-wired pages remain alive. The modern shell hides the native tab
bar, routes page selection through the Fluent navigation, and wraps every page in a
V0.1.7 presentation layer without reimplementing its business behaviour.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QGroupBox, QLabel, QHBoxLayout, QTabWidget, QVBoxLayout, QWidget, QPushButton, QScrollArea, QHeaderView, QMenu

from douk_manager.gui import MainWindow as LegacyMainWindow
from ..widgets.session_log_view import install_session_logs
from douk_manager.activity_reasons import GateReason

from ..pages.legacy_page import ModernLegacyPage
from ..pages.completed_overview import CompletedOverviewPage
from ..pages.feature_reflow import _REFLOWERS
from ..pages.overview_page import ModernOverviewPage
from douk_manager.core.log_scan_budget import note_page_change
from douk_manager.core.search_index import SearchIndex, SearchMatch, AccountIdentity
from douk_manager.core.search_paths import FileIdentity
from douk_manager.startup import StartupState
from ..pages.account_search_model import AccountSearchModel
from ..pages.account_audit_page import bind_audit_owner
from ..pages.watchlist_page import bind_watchlist_owner, sync_watchlist_page, _property as _watchlist_property
from ..pages.watchlist_presentation import WatchlistDisplaySession, valid_preview
from ..pages.collector_page import bind_collector_owner, finish_collector_page
from douk_manager.background import ClosePolicy, TaskSpec
from douk_manager.core.watchlist_promotion import PromotionPreview, PromotionResult
from ..pages.log_locator_page import LogLocatorPage
from ..widgets.search_outline import outline, show_location_feedback
from ..widgets.keyboard_focus import KeyboardFocusController
from ..widgets.control_density import ControlDensity, density_stylesheet
from ..widgets.search_buttons import button_entries, ButtonTarget
from douk_manager.ui_state import ReducedMotionPreference, SearchLogPreference
from ..dialogs.command_palette import CommandPalette
from ..theme.readability import feature_readability_stylesheet, install_pixel_font_style_compatibility
from ..theme.theme_manager import ThemeManager, ThemeMode
from ..widgets.status_pill import StatusKind
from ..icons import vector_icon
from .global_header import GlobalHeader
from .navigation import NavigationItem, NavigationSidebar
from .activity_center import ActivityCenter


class _StandardMenuThemeFilter(QObject):
    """Opt owned standard menus into QSS without changing custom menus."""

    def eventFilter(self, watched, event) -> bool:
        if event.type() not in (QEvent.Type.Polish, QEvent.Type.Show) or not isinstance(watched, QMenu):
            return False
        if watched.objectName() == "modernStatusMenu" or watched.styleSheet():
            return False
        ancestor = watched.parentWidget()
        while ancestor is not None and not isinstance(ancestor, ModernMainWindow):
            ancestor = ancestor.parentWidget()
        if ancestor is not None:
            if watched.property("standardPopupTheme") is not True:
                watched.setProperty("standardPopupTheme", True)
                # A local comment invalidates Qt's cached selector match while
                # leaving all actual rules in the owner's current stylesheet.
                watched.setStyleSheet("/* Standard menu inherits its owner's theme. */")
        return False


class ModernMainWindow(LegacyMainWindow):
    """V0.1.7 shell layered around the proven V0.1.6 window."""

    _OVERVIEW_SLUG = "overview"
    _PAGE_SLUGS = {
        "账号任务": "account-task",
        "账号审计": "account-audit",
        "批次生成": "batch-generation",
        "下载队列": "download-queue",
        "账号采集": "account-collector",
        "观察名单": "watchlist",
        "截图与索引": "screenshot-index",
        "路径与安全设置": "settings",
        "下载结果": "download-results",
        "结果看板": "result-dashboard",
    }
    _LABEL_OVERRIDES = {
        "路径与安全设置": "设置",
    }
    _NAV_SECTIONS = {
        "总览": "overview",
        "结果看板": "overview",
        "下载结果": "overview",
        "账号任务": "production",
        "批次生成": "production",
        "下载队列": "production",
        "账号采集": "account-data",
        "账号审计": "account-data",
        "观察名单": "account-data",
        "截图与索引": "assets",
        "日志定位": "locate-maintenance",
    }
    _NAV_ORDER = (
        "总览",
        "结果看板",
        "下载结果",
        "账号任务",
        "批次生成",
        "下载队列",
        "账号采集",
        "账号审计",
        "观察名单",
        "截图与索引",
        "日志定位",
        "设置",
    )
    _PAGE_DESCRIPTIONS = {
        "账号任务": "创建与执行账号任务；原有账号表达式、Earliest、智能跳过和任务动作完整保留。",
        "账号审计": "审计账号状态、筛选建议并应用决定；所有审计模型与原操作逻辑保持不变。",
        "批次生成": "按账号范围批量生成任务模板；继续使用 V0.1.6 的生成规则与文件写入流程。",
        "下载队列": "管理任务队列、顺序与本次运行控制；暂停、恢复、取消和日志行为保持原样。",
        "账号采集": "管理采集服务、Excel 与收集箱；继续复用原采集后台服务和现有操作入口。",
        "观察名单": "查看需要复查的 W 记录；严格打开主页，预览并确认 W→A 转正，保留显式恢复入口。",
        "截图与索引": "维护截图收集箱、视频目录、索引与快捷方式；原扫描和构建流程保持不变。",
        "下载结果": "浏览 DownloadTask 任务结果与筛选条件；继续使用原任务日志读取和刷新逻辑。",
        "结果看板": "汇总任务完整性、可靠性、状态分布与账号关注项；数据全部来自原结果模型。",
        "设置": "配置正式路径、Startup 观察数据恢复、下载引擎与回退历史；安全校验和正式数据边界保持原样。",
    }

    def __init__(self, *, window_state_store=None) -> None:
        install_pixel_font_style_compatibility()
        super().__init__(window_state_store=window_state_store)
        self._search_log_preference = SearchLogPreference(self._window_state_store)
        self._reduced_motion_preference = ReducedMotionPreference(self._window_state_store)
        self.reduced_motion_checkbox.setChecked(self._reduced_motion_preference.enabled)
        self.reduced_motion_checkbox.toggled.connect(self._set_reduced_motion)
        self._sync_reduced_motion_status()
        self._modern_shell_install_error: Exception | None = None
        self._modern_status_timer: QTimer | None = None
        self._modern_theme = ThemeManager(parent=self, store=self._window_state_store,
                                          style_hints=QApplication.instance().styleHints())
        self.theme_strategy_combo.setCurrentIndex(self.theme_strategy_combo.findData(self._modern_theme.strategy))
        self.theme_strategy_combo.currentIndexChanged.connect(
            lambda: self._modern_theme.set_strategy(self.theme_strategy_combo.currentData()))
        self._modern_theme.strategy_changed.connect(self._sync_theme_strategy)
        self._modern_theme.save_failed.connect(
            lambda: self.theme_save_status.setText("主题已应用，但偏好保存失败；重启后可能无法保留。"))
        try:
            self._install_modern_shell()
            self._theme_settings_page.layout().insertWidget(0, self._theme_settings_box)
            self._install_ui_session_logs()
        except Exception as exc:  # pragma: no cover - defensive fallback.
            self._modern_shell_install_error = exc
            self.controller.logger.exception(
                "现代 UI 外壳安装失败，已保留 V0.1.6 原界面：%s", exc
            )

    def _install_ui_session_logs(self):
        install_session_logs(self)

    def _open_ui_session_log(self, kind):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        channel = getattr(self, "_ui_session_logs", {}).get(kind)
        if channel is None:
            return
        path = channel.model.openable_path()
        if path is None:
            channel.open_error = "当前会话文件不可打开，请核对保存位置。"
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            channel.open_error = "文件已保存，但未能打开；请核对保存位置。"
        else:
            channel.open_error = ""
        channel.changed.emit()

    def _settings_tab(self) -> QWidget:
        page = super()._settings_tab()
        box = QGroupBox("外观")
        layout = QVBoxLayout(box)
        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel("主题"))
        self.theme_strategy_combo = QComboBox()
        for label, value in (("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")):
            self.theme_strategy_combo.addItem(label, value)
        theme_row.addWidget(self.theme_strategy_combo)
        self.theme_save_status = QLabel("更改后立即生效并保存。")
        self.theme_save_status.setWordWrap(True)
        theme_row.addWidget(self.theme_save_status, 1)
        layout.addLayout(theme_row)
        motion_row = QHBoxLayout()
        motion_row.addWidget(QLabel("动画"))
        self.reduced_motion_checkbox = QCheckBox("减少动效")
        self.reduced_motion_checkbox.setObjectName("reducedMotionCheckbox")
        self.reduced_motion_checkbox.setAccessibleName("减少活动中心抽屉动效")
        motion_row.addWidget(self.reduced_motion_checkbox)
        self.reduced_motion_status = QLabel()
        self.reduced_motion_status.setObjectName("reducedMotionStatus")
        self.reduced_motion_status.setStyleSheet("font-size:13px;")
        self.reduced_motion_status.setWordWrap(True)
        motion_row.addWidget(self.reduced_motion_status, 1)
        layout.addLayout(motion_row)
        box.setParent(page)
        self._theme_settings_page = page
        self._theme_settings_box = box
        return page

    def _watchlist_tab(self):
        page = super()._watchlist_tab()
        self._watchlist_display_session = WatchlistDisplaySession()
        bind_watchlist_owner(page, self)
        return page

    def _collector_tab(self):
        page = super()._collector_tab()
        bind_collector_owner(page, self)
        return page

    def _sync_collector_page(self):
        presenter = getattr(self, "_collector_page_presenter", None)
        if presenter is not None:
            presenter.sync()

    def _render_health_snapshot(self, health):
        result = super()._render_health_snapshot(health)
        self._sync_collector_page()
        return result

    def _check_collector_page_service(self):
        presenter = getattr(self, "_collector_page_presenter", None)
        if presenter is None or not presenter.check.isEnabled():
            return
        spec = TaskSpec(task_type="collector_service_check", display_name="检查采集服务状态",
                        resource_keys=frozenset({"collector_process"}),
                        deduplicate_key="collector_service_check", cancellable=True,
                        close_policy=ClosePolicy.CANCEL)
        self._submit_background(spec, lambda context: self.controller.check_collector_service(context),
                                output=self.collector_output, buttons=(presenter.check,),
                                on_success=presenter.check_finished,
                                on_removed=self._sync_collector_page)

    def _open_collector_page_log(self):
        path = self.controller.collector.last_log_path
        root = self.controller.paths.collector_logs
        target = path if path is not None and path.is_file() and path.resolve().is_relative_to(root.resolve()) else root
        self._open_path(target)

    def _update_watchlist_button_states(self):
        result = super()._update_watchlist_button_states()
        if not hasattr(self, "_watchlist_display_session"):
            return result
        self._set_activity_gate(self.watchlist_refresh_button,
            self.controller.startup_state is StartupState.READY,
            GateReason("当前管理器尚未就绪，暂不可刷新观察名单。", "请先完成启动检查。"))
        record = self._selected_watchlist_record()
        snapshot = self._watchlist_snapshot
        revision = snapshot.revision if snapshot is not None else None
        preview = valid_preview(record, revision, self._watchlist_promotion_preview)
        retry = (self.watchlist_retry_button.isEnabled() and preview is not None
                 and preview.formal_status == "retry_required"
                 and isinstance(record.get("promotion_recovery"), dict))
        self.watchlist_retry_button.setVisible(bool(retry))
        if record and record.get("promotion_recovery") is not None and self.watchlist_archive_button.isEnabled():
            self._set_activity_gate(self.watchlist_archive_button, False, GateReason(
                "存在转正待恢复记录，当前不可归档。", "请先重新预览并完成原恢复流程。"))
        for button in (self.watchlist_preview_button, self.watchlist_confirm_button, self.watchlist_retry_button):
            _watchlist_property(button, "legacyRole", "secondary")
        primary = (self.watchlist_retry_button if retry else self.watchlist_confirm_button
                   if self.watchlist_confirm_button.isEnabled() else self.watchlist_preview_button
                   if self.watchlist_preview_button.isEnabled() else None)
        if primary is not None:
            _watchlist_property(primary, "legacyRole", "primary")
        sync_watchlist_page(self)
        return result

    def _watchlist_selection_changed(self):
        result = super()._watchlist_selection_changed()
        sync_watchlist_page(self)
        return result

    def _apply_watchlist_snapshot(self, snapshot, *, preserve_output=False, quiet=False):
        result = super()._apply_watchlist_snapshot(snapshot, preserve_output=preserve_output, quiet=quiet)
        sync_watchlist_page(self)
        return result

    def _apply_watchlist_promotion_preview(self, preview):
        result = super()._apply_watchlist_promotion_preview(preview)
        self._watchlist_display_session.previewed(preview)
        if isinstance(preview, PromotionPreview) and preview.formal_status in {"formal_exists", "recovery_ready"}:
            self._replace_info(self.watchlist_output,
                f"W{preview.w_id} 转正预览通过。",
                f"正式目标已存在：A{preview.existing_a_number}；确认后只补齐 W 状态，不重复追加。",
                f"captured_nickname：{preview.captured_nickname or '（空白已确认）'}；抖音号：{preview.douyin_id}。",
                "正式 JSON 与 Excel 的目标记录已核对一致；确认执行前仍会重新核对。")
        sync_watchlist_page(self)
        return result

    def _submit_watchlist_promotion(self, *, w_id, revision, retry_attempt_id):
        session = self._watchlist_display_session
        session.begin(w_id, revision, self._watchlist_promotion_preview)
        try:
            result = super()._submit_watchlist_promotion(w_id=w_id, revision=revision, retry_attempt_id=retry_attempt_id)
        except BaseException:
            session.rejected()
            raise
        sync_watchlist_page(self)
        session.rejected()
        sync_watchlist_page(self)
        return result

    def _watchlist_promotion_succeeded(self, payload):
        self._watchlist_display_session.succeeded(payload)
        result = super()._watchlist_promotion_succeeded(payload)
        if isinstance(payload, PromotionResult) and (payload.recovered_existing or payload.formal_status in {"formal_exists", "recovery_ready"}):
            self._replace_info(self.watchlist_output,
                f"W{payload.w_id} 已完成转正：A{payload.a_number}。",
                "正式 JSON 与 Excel 的原有目标已核对，本次未追加；仅完成 W 状态。",
                "W 记录和历史保留；正在刷新观察名单显示。")
        sync_watchlist_page(self)
        return result

    def _watchlist_promotion_failed(self, payload):
        self._watchlist_display_session.failed(getattr(payload, "message", str(payload)), writing=True)
        result = super()._watchlist_promotion_failed(payload)
        sync_watchlist_page(self)
        return result

    def _watchlist_mutation_succeeded(self, snapshot):
        result = super()._watchlist_mutation_succeeded(snapshot)
        sync_watchlist_page(self)
        return result

    def _watchlist_background_failed(self, payload):
        session = getattr(self, "_watchlist_display_session", None)
        if session is not None:
            session.failed(getattr(payload, "message", str(payload)))
        result = super()._watchlist_background_failed(payload)
        sync_watchlist_page(self)
        return result

    def _account_audit_tab(self):
        page = super()._account_audit_tab()
        old_model = self._account_audit_model
        self._account_audit_model = AccountSearchModel(self)
        self.account_audit_table.setModel(self._account_audit_model)
        old_model.deleteLater()
        self.account_audit_table.selectionModel().selectionChanged.connect(self._show_account_audit_selection_details)
        self.account_audit_table.selectionModel().selectionChanged.connect(self._update_profile_button_states)
        self.account_audit_table.selectionModel().selectionChanged.connect(self._sync_account_search_gates)
        self.account_audit_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.account_audit_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        self.account_audit_table.verticalHeader().setDefaultSectionSize(48)
        for notice in (self.account_audit_notice, self.account_audit_warnings):
            notice.setStyleSheet("")
            notice.setProperty("legacyBanner", True)
            notice.setProperty("legacyBannerKind", "warning")
        self.account_master_refresh_button = QPushButton("刷新主档（只读）")
        self.account_master_refresh_button.clicked.connect(self._refresh_account_master)
        page.layout().itemAt(0).layout().insertWidget(0, self.account_master_refresh_button)
        self._refresh_account_master()
        bind_audit_owner(page, self)
        return page

    def _refresh_account_master(self):
        if not isinstance(getattr(self, "_account_audit_model", None), AccountSearchModel):
            return
        model = self._account_audit_model
        changed = model.refresh_master(self.controller.paths.master_settings)
        if changed:
            self.account_audit_table.clearSelection()
            self.account_audit_details.clear()
        self.account_audit_visible_count.setText(f"显示 {model.visible_count} / {model.total_count}")
        self.account_audit_warnings.setText(model.read_error or (
            "主档已变化，审计过期；主档字段为当前值，旧审计证据不能应用。请手动重新审计。" if model.report and not model.audit_current
            else "尚未审计；可只读浏览当前主档，审计字段尚未生成。" if not model.report
            else "\n".join(f"警告：{warning}" for warning in model.report.warnings)))
        self._update_profile_button_states()
        self._sync_account_search_gates()

    def _apply_account_audit_report(self, report):
        # Keep the original report/result workflow and automatic re-audit after apply.
        super()._apply_account_audit_report(report)
        self._refresh_account_master()

    def _selected_account_audit_a_number(self):
        model = getattr(self, "_account_audit_model", None)
        if not isinstance(model, AccountSearchModel):
            return super()._selected_account_audit_a_number()
        rows = self.account_audit_table.selectionModel().selectedRows(0)
        master = model.master_at(rows[0].row()) if len(rows) == 1 else None
        return master.a_number if master else None

    def _show_account_audit_selection_details(self, *_args):
        model = getattr(self, "_account_audit_model", None)
        if not isinstance(model, AccountSearchModel):
            return super()._show_account_audit_selection_details()
        rows = self.account_audit_table.selectionModel().selectedRows(0)
        master = model.master_at(rows[0].row()) if rows else None
        if master and not model.entry_at(rows[0].row()):
            self.account_audit_details.setPlainText(
                f"A{master.a_number}\n备注：{master.mark}\n主页：{master.url}\n"
                + ("审计过期，请手动重新审计。" if model.report else "尚未审计；这是只读主档信息。"))
        else:
            super()._show_account_audit_selection_details()
        self._sync_account_audit_page()

    def _sync_account_search_gates(self, *_args):
        model = getattr(self, "_account_audit_model", None)
        if not isinstance(model, AccountSearchModel):
            return
        busy = any(b.generation_key in ("account_audit_scan", "account_audit_apply")
                   for b in getattr(self, "_background_bindings", {}).values())
        ready = self.controller.startup_state is StartupState.READY and not busy
        selected = bool(self.account_audit_table.selectionModel().selectedRows(0))
        valid = ready and model.audit_current and selected
        if self.controller.startup_state is not StartupState.READY:
            reason = self._activity_startup_reason()
        elif busy:
            reason = self._activity_busy_reason(("account_audit_scan", "account_audit_apply"),
                                                "账号审计扫描或写入正在进行。")
        elif not model.audit_current:
            reason = GateReason("尚未审计或审计结果已过期。", "请先重新审计，再选择账号并作出决定。")
        else:
            reason = GateReason("尚未选择账号。", "请先选择需要作出决定的账号。")
        for button in self.account_audit_decision_buttons:
            self._set_activity_gate(button, valid, reason)
        no_decisions = GateReason("当前没有待应用的决定。", "请先为所选账号作出决定。")
        self._set_activity_gate(self.account_audit_apply_button,
                                valid and bool(self._account_audit_decisions),
                                reason if not valid else no_decisions)
        self._set_activity_gate(self.account_audit_clear_button,
                                ready and bool(self._account_audit_decisions),
                                reason if not ready else no_decisions)
        self._sync_account_audit_page()

    def _apply_action_gate(self):
        super()._apply_action_gate()
        self._sync_account_search_gates()
        self._sync_collector_page()
        self._sync_post_page()

    def _sync_post_page(self):
        presenter = getattr(self, "_post_page_presenter", None)
        if presenter is not None:
            presenter.sync()

    def _update_account_audit_pending(self):
        super()._update_account_audit_pending()
        self._sync_account_search_gates()

    def _preview_and_apply_account_audit(self):
        self._refresh_account_master()
        if not self._account_audit_model.audit_current:
            self._search_feedback("审计尚未生成或已过期，请手动重新审计；未应用决定。")
            return
        super()._preview_and_apply_account_audit()
        self._sync_account_audit_page()

    def _sync_account_audit_page(self):
        presenter = getattr(self, "_audit_page_presenter", None)
        if presenter is not None and self.tabs.currentIndex() == self.audit_tab_index:
            presenter.sync()

    def _start_account_audit_scan(self):
        result = super()._start_account_audit_scan()
        self._sync_account_audit_page()
        return result

    def _account_audit_progressed(self, progress):
        result = super()._account_audit_progressed(progress)
        self._sync_account_audit_page()
        return result

    def _apply_account_audit_filter(self, value=None):
        result = super()._apply_account_audit_filter(value)
        self._sync_account_search_gates()
        return result

    def _account_audit_applied(self, result):
        value = super()._account_audit_applied(result)
        self._sync_account_audit_page()
        return value

    def _account_audit_failed(self, payload):
        result = super()._account_audit_failed(payload)
        self._sync_account_audit_page()
        return result

    def _account_audit_cancelled(self):
        result = super()._account_audit_cancelled()
        self._sync_account_audit_page()
        return result

    def _account_audit_task_removed(self):
        result = super()._account_audit_task_removed()
        self._sync_account_audit_page()
        return result

    def _account_audit_apply_removed(self):
        result = super()._account_audit_apply_removed()
        self._sync_account_audit_page()
        return result

    def _cancel_account_audit_task(self):
        result = super()._cancel_account_audit_task()
        self._sync_account_audit_page()
        return result

    def _sync_theme_strategy(self, strategy: str) -> None:
        self.theme_strategy_combo.blockSignals(True)
        self.theme_strategy_combo.setCurrentIndex(self.theme_strategy_combo.findData(strategy))
        self.theme_strategy_combo.blockSignals(False)
        self.theme_save_status.setText("更改后立即生效并保存。")

    def _sync_reduced_motion_status(self):
        preference = self._reduced_motion_preference
        mode = "即时打开、关闭" if preference.enabled else "200毫秒滑动"
        self.reduced_motion_status.setText(preference.warning or f"活动中心使用{mode}；更改后立即生效并保存。")

    def _set_reduced_motion(self, enabled):
        self._reduced_motion_preference.set_enabled(enabled)
        self.activity_center.set_reduced_motion(enabled)
        self._sync_reduced_motion_status()

    @classmethod
    def _assert_page_slug_contract(cls) -> None:
        configured_slugs = tuple(cls._PAGE_SLUGS.values())
        reflow_slugs = set(_REFLOWERS)
        if (
            len(configured_slugs) != 10
            or len(set(configured_slugs)) != len(configured_slugs)
            or reflow_slugs != set(configured_slugs)
        ):
            raise RuntimeError(
                "page slug/reflow contract mismatch: "
                f"pages={configured_slugs!r}, reflowers={sorted(reflow_slugs)!r}"
            )

    def _apply_modern_theme(self, *_args) -> None:
        theme = self._modern_theme
        p = theme.palette
        if not hasattr(self, "_standard_widget_base_stylesheet"):
            self._standard_widget_base_stylesheet = self.styleSheet()
        if not hasattr(self, "_standard_menu_theme_filter"):
            app = QApplication.instance()
            menu_filter = getattr(app, "_douk_standard_menu_theme_filter", None)
            if menu_filter is None:
                menu_filter = _StandardMenuThemeFilter(app)
                app.installEventFilter(menu_filter)
                app._douk_standard_menu_theme_filter = menu_filter
            self._standard_menu_theme_filter = menu_filter
        self.setStyleSheet(
            self._standard_widget_base_stylesheet + "\n\n" + theme.transient_stylesheet()
        )
        self._modern_root.setStyleSheet(
            theme.stylesheet() + "\n\n" + feature_readability_stylesheet(p)
            + "\n\n" + density_stylesheet()
        )
        if hasattr(self, "_control_density"):
            self._control_density.set_width(self.width(), force=True)
        palette = self._modern_root.palette()
        for role, colour in (
            (QPalette.ColorRole.Window, p.app_background),
            (QPalette.ColorRole.Base, p.surface),
            (QPalette.ColorRole.Text, p.text_primary),
            (QPalette.ColorRole.WindowText, p.text_primary),
            (QPalette.ColorRole.Mid, p.border),
            (QPalette.ColorRole.PlaceholderText, p.text_secondary),
        ):
            palette.setColor(role, QColor(colour))
        self._modern_root.setPalette(palette)
        if hasattr(self, "log_locator_page"):
            self.log_locator_page.apply_palette(p)
        dark = theme.mode is ThemeMode.DARK
        for chart in (
            self.modern_overview.trend_chart,
            self.modern_overview.donut_chart,
            self.modern_overview.throughput_chart,
        ):
            chart.setProperty("darkTheme", dark)
            chart.update()
        button = self.modern_header.theme_button
        button.setIcon(vector_icon("sun" if dark else "moon", color=p.text_primary))
        button.setToolTip("切换到白色主题" if dark else "切换到深色主题")
        button.setAccessibleName(button.toolTip())
        self.modern_overview.diagnostic_toggle.setIcon(
            vector_icon("info", color=p.text_muted, size=16)
        )
        refresh = getattr(self.modern_overview, "refresh_button", None)
        if refresh is not None:
            refresh.setIcon(vector_icon("refresh", color=p.primary, size=16))
        self._modern_root.update()
        command_palette = getattr(self, "_command_palette", None)
        if command_palette is not None:
            command_palette.apply_palette(p)
        if hasattr(self, "activity_center"):
            self.activity_center.apply_palette(p)
            self.modern_sidebar.apply_activity_palette(p)

    def _install_modern_shell(self) -> None:
        self._assert_page_slug_contract()
        legacy_tabs = self.centralWidget()
        if not isinstance(legacy_tabs, QTabWidget):
            raise RuntimeError("V0.1.6 central widget is no longer QTabWidget")

        current_index = legacy_tabs.currentIndex()
        corner = legacy_tabs.cornerWidget(Qt.Corner.TopRightCorner)
        tab_bar = legacy_tabs.tabBar()
        previous_tab_bar_visible = tab_bar.isVisible()
        previous_corner_visible = bool(corner and corner.isVisible())
        original_pages = tuple(
            (legacy_tabs.widget(index), legacy_tabs.tabText(index))
            for index in range(legacy_tabs.count())
        )

        taken = self.takeCentralWidget()
        if taken is not legacy_tabs:
            if taken is not None:
                self.setCentralWidget(taken)
            raise RuntimeError("failed to detach the V0.1.6 tab container")

        modern_root: QWidget | None = None
        modern_overview: ModernOverviewPage | None = None
        modern_feature_pages: dict[str, ModernLegacyPage] = {}
        legacy_feature_pages: dict[str, QWidget] = {}
        page_slugs_by_widget: dict[QWidget, str] = {}
        try:
            if not original_pages:
                raise RuntimeError("V0.1.6 pages are missing")

            previous_block = legacy_tabs.blockSignals(True)
            try:
                overview_page, overview_label = original_pages[0]
                legacy_tabs.removeTab(0)
                if (
                    os.environ.get("DOUK_MANAGER_PREVIEW_MOCK_DATA") == "1"
                    and os.environ.get("DOUK_MANAGER_PREVIEW_LOG_DATA") != "1"
                ):
                    modern_overview = ModernOverviewPage(self, overview_page)
                else:
                    modern_overview = CompletedOverviewPage(self, overview_page)
                legacy_tabs.insertTab(0, modern_overview, overview_label)
                page_slugs_by_widget[modern_overview] = self._OVERVIEW_SLUG

                for index in range(1, len(original_pages)):
                    original_page, original_label = original_pages[index]
                    # The preceding replacement keeps all later indexes stable.
                    current_page = legacy_tabs.widget(index)
                    if current_page is not original_page:
                        raise RuntimeError(f"legacy page index changed during migration: {index}")
                    legacy_tabs.removeTab(index)
                    slug = self._PAGE_SLUGS.get(original_label)
                    if slug is None:
                        raise RuntimeError(
                            f"missing stable page slug for legacy label: {original_label!r}"
                        )
                    display_label = self._LABEL_OVERRIDES.get(original_label, original_label)
                    wrapper = ModernLegacyPage(
                        original_page,
                        slug=slug,
                        title=display_label,
                        subtitle=self._PAGE_DESCRIPTIONS.get(
                            display_label,
                            "V0.1.6 原功能与数据流保持不变，仅升级页面视觉与布局。",
                        ),
                    )
                    if slug == self._PAGE_SLUGS["账号采集"]:
                        finish_collector_page(wrapper)
                    legacy_tabs.insertTab(index, wrapper, original_label)
                    modern_feature_pages[slug] = wrapper
                    legacy_feature_pages[slug] = original_page
                    page_slugs_by_widget[wrapper] = slug
                legacy_tabs.setCurrentIndex(min(current_index, legacy_tabs.count() - 1))
            finally:
                legacy_tabs.blockSignals(previous_block)

            modern_root = QWidget(self)
            modern_root.setProperty("modernUi", True)
            modern_root.setObjectName("modernRoot")
            root_layout = QVBoxLayout(modern_root)
            root_layout.setContentsMargins(0, 0, 0, 0)
            root_layout.setSpacing(0)

            header = GlobalHeader(parent=modern_root)
            root_layout.addWidget(header)

            body = QWidget(modern_root)
            body.setProperty("modernUi", True)
            body_layout = QHBoxLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(0)

            self.log_locator_page = LogLocatorPage(self.controller.paths)
            self.log_locator_page.search_requested.connect(self._open_command_palette)
            legacy_tabs.addTab(self.log_locator_page, "日志定位")
            page_slugs_by_widget[self.log_locator_page] = "log-locator"
            self._page_slugs_by_widget = page_slugs_by_widget
            page_indexes = {
                self._display_label_for_index(index): index
                for index in range(legacy_tabs.count())
            }
            navigation_items = tuple(
                NavigationItem(
                    route=self._route_for_index(page_indexes[label]),
                    label=label,
                    placement="bottom" if label == "设置" else "main",
                    section=self._NAV_SECTIONS.get(label, ""),
                )
                for label in self._NAV_ORDER
                if label in page_indexes
            )
            sidebar = NavigationSidebar(navigation_items, body)
            body_layout.addWidget(sidebar)

            legacy_tabs.setParent(body)
            legacy_tabs.setObjectName("modernPageHost")
            legacy_tabs.setDocumentMode(True)
            tab_bar.hide()
            if corner is not None:
                corner.hide()
            body_layout.addWidget(legacy_tabs, 1)
            root_layout.addWidget(body, 1)

            self.setCentralWidget(modern_root)
            self._modern_root = modern_root
            self.modern_header = header
            self.modern_sidebar = sidebar
            self.modern_overview = modern_overview
            self.modern_feature_pages = modern_feature_pages
            self._legacy_overview_page = original_pages[0][0]
            self._legacy_feature_pages = legacy_feature_pages
            self._legacy_tab_corner = corner
            self.activity_center = ActivityCenter(body)
            self.activity_center.set_reduced_motion(self._reduced_motion_preference.enabled)
            self.activity_center.apply_palette(self._modern_theme.palette)
            self.activity_center.cancel_requested.connect(self._cancel_activity_task)
            self.activity_center.locate_requested.connect(self._locate_activity_action)
            self.activity_center.closed.connect(lambda: self.modern_sidebar.activity_button.setFocus())
            sidebar.activity_requested.connect(self._toggle_activity_center)

            self._task_search_notice = QLabel(self.task_list.parentWidget())
            self._task_search_notice.setWordWrap(True)
            self._task_search_notice.setTextFormat(Qt.TextFormat.PlainText)
            self._task_search_notice.setObjectName("taskSearchLocationNotice")
            self._task_search_notice.setStyleSheet("border: 1px solid #e78b16; border-radius: 5px; padding: 8px; color: #e78b16; background: transparent;")
            task_layout = self.task_list.parentWidget().layout()
            task_layout.insertWidget(max(0, task_layout.indexOf(self.task_list)), self._task_search_notice)
            self._task_search_notice.hide()

            sidebar.route_requested.connect(self._on_modern_route_requested)
            header.search_submitted.connect(self._on_header_search)
            header.command_requested.connect(self._open_command_palette)
            header.status_action_requested.connect(self._on_status_action_requested)
            legacy_tabs.currentChanged.connect(self._on_legacy_tab_changed_for_shell)
            self._on_legacy_tab_changed_for_shell(legacy_tabs.currentIndex())

            header.theme_button.clicked.connect(self._modern_theme.toggle)
            header.settings_requested.connect(lambda: self.navigate_to_page_label("设置"))
            self._command_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
            self._command_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            self._command_shortcut.activated.connect(self._open_command_palette)
            self._modern_theme.theme_changed.connect(self._apply_modern_theme)
            self._control_density = ControlDensity(
                self, (*legacy_feature_pages.values(), self.log_locator_page))
            self._apply_modern_theme()

            self._keyboard_focus = KeyboardFocusController(self, self._modern_theme)

            self._modern_status_timer = QTimer(self)
            self._modern_status_timer.setInterval(250)
            self._modern_status_timer.timeout.connect(self._sync_modern_status)
            self._modern_status_timer.start()
            self._sync_modern_status()
            QTimer.singleShot(0, self._sync_responsive_shell)
        except Exception:
            if modern_root is not None and self.centralWidget() is modern_root:
                self.takeCentralWidget()
            previous_block = legacy_tabs.blockSignals(True)
            try:
                while legacy_tabs.count():
                    legacy_tabs.removeTab(0)
                for index, (page, label) in enumerate(original_pages):
                    page.setParent(legacy_tabs)
                    legacy_tabs.insertTab(index, page, label)
                if legacy_tabs.count():
                    legacy_tabs.setCurrentIndex(min(current_index, legacy_tabs.count() - 1))
            finally:
                legacy_tabs.blockSignals(previous_block)
            legacy_tabs.setParent(self)
            self.setCentralWidget(legacy_tabs)
            tab_bar.setVisible(previous_tab_bar_visible)
            if corner is not None:
                corner.setVisible(previous_corner_visible)
            raise

    def _display_label_for_index(self, index: int) -> str:
        label = self.tabs.tabText(index)
        return self._LABEL_OVERRIDES.get(label, label)

    def _route_for_index(self, index: int) -> str:
        page = self.tabs.widget(index)
        slug = getattr(self, "_page_slugs_by_widget", {}).get(page)
        if slug is None:
            raise RuntimeError(f"no stable page slug for tab index {index}")
        return f"page:{slug}"

    def navigate_to_page_label(self, label: str) -> bool:
        target = label.strip()
        for index in range(self.tabs.count()):
            if self._display_label_for_index(index) == target:
                self.tabs.setCurrentIndex(index)
                return True
        return False

    def _on_header_search(self, query: str) -> None:
        self._open_command_palette(query)

    def _on_status_action_requested(self, key: str) -> None:
        if key == "collector":
            self.navigate_to_page_label("账号采集")

    def _command_page_entries(self) -> tuple[SearchMatch, ...]:
        return tuple(
            SearchMatch(
                "page",
                item.label,
                NavigationSidebar.SECTION_TITLES.get(item.section, "页面 / 功能"),
                item.route,
            )
            for item in self.modern_sidebar.items
        )

    def _open_command_palette(self, query: str = "") -> None:
        if hasattr(self, "activity_center"):
            self.activity_center.dismiss(immediate=True)
        current = getattr(self, "_command_palette", None)
        if current is not None and current.isVisible():
            current.reject()
            return
        palette = CommandPalette(
            page_entries=self._command_page_entries(),
            button_entries=self._command_button_entries(),
            search_index=SearchIndex(self.controller.paths),
            log_preference=self._search_log_preference,
            parent=self,
        )
        palette.apply_palette(self._modern_theme.palette)
        palette.set_initial_query(query)
        palette.entry_activated.connect(self._activate_command_entry)
        palette.finished.connect(lambda _result: self._clear_command_palette(palette))
        self._command_palette = palette
        host_shortcut = getattr(self, "_command_shortcut", None)
        if host_shortcut is not None:
            host_shortcut.setEnabled(False)
        palette.show()
        palette.raise_()

    def _clear_command_palette(self, palette: CommandPalette) -> None:
        if getattr(self, "_command_palette", None) is palette:
            self._command_palette = None
            host_shortcut = getattr(self, "_command_shortcut", None)
            if host_shortcut is not None:
                host_shortcut.setEnabled(True)
            header = getattr(self, "modern_header", None)
            if header is not None:
                target = header.search_button if header.search.isHidden() else header.search
                target.setFocus(Qt.FocusReason.PopupFocusReason)
        palette.deleteLater()

    def _activate_command_entry(self, entry: SearchMatch) -> None:
        if entry.kind == "page":
            self._on_modern_route_requested(str(entry.payload))
        elif entry.kind == "account":
            self._locate_account_from_command(entry)
        elif entry.kind == "task":
            self._locate_task_from_command(entry)
        elif entry.kind == "log":
            self._locate_log_from_command(entry)
        elif entry.kind == "button":
            target = entry.payload
            if not isinstance(target, ButtonTarget) or target.widget() is None:
                self._search_feedback("按钮已失效或不再存在，请重新搜索。")
                return
            self._on_modern_route_requested(target.route)
            if target.reveal is not None:
                target.reveal()
            self._point_to_widget(target.widget())

    def _search_feedback(self, message):
        self.statusBar().showMessage(message, 7000)

    def _command_button_entries(self):
        result = []
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            route = self._route_for_index(index)
            reveals = []
            if route == f"page:{self._OVERVIEW_SLUG}":
                reveals.append((self._legacy_overview_page,
                                lambda: self.modern_overview.set_diagnostics_expanded(True)))
            if route == "page:result-dashboard":
                reveals.append((self.log_stats_content,
                                lambda: self.log_stats_expand_button.setChecked(True)))
            if getattr(page, "page_slug", None) == "settings":
                settings_page = page.legacy_page
                for fold in getattr(settings_page, "_settings_engine_folds", ()):
                    reveals.append((fold.body, lambda fold=fold: fold.set_expanded(True)))
            result.extend(button_entries(page, self._display_label_for_index(index),
                                         route, reveals=reveals))
        return tuple(result)

    def _point_to_widget(self, widget):
        if widget is None:
            self._search_feedback("目标控件不存在，未定位。")
            return
        QApplication.processEvents()
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget, 24, 24)
            parent = parent.parentWidget()
        if not widget.isVisible():
            self._search_feedback("目标当前不可达，未执行任何操作。")
            return
        outline(widget)
        message = "仅定位：" + ("当前不可用，未解除门禁。" if not widget.isEnabled() else "未执行操作。")
        self._search_feedback(message)
        if isinstance(widget, QPushButton):
            show_location_feedback(widget, message)

    def _locate_account_from_command(self, entry: SearchMatch) -> None:
        if not SearchIndex(self.controller.paths).is_current(entry):
            self._search_feedback("主档已变化，请重新搜索；未定位旧编号。")
            return
        self.navigate_to_page_label("账号审计")
        self._refresh_account_master()
        if (not isinstance(entry.identity, AccountIdentity) or
                self._account_audit_model.master_version != entry.identity.master_version):
            self._search_feedback("主档版本变化，请重新搜索；未定位旧编号。")
            return
        self.account_audit_filter.setCurrentIndex(self.account_audit_filter.findData("all"))
        self.account_audit_search.clear()
        self._apply_account_audit_filter()
        self.account_audit_table.clearSelection()
        self._update_profile_button_states()
        self._sync_account_search_gates()
        for row in range(self._account_audit_model.rowCount()):
            if self._account_audit_model.master_at(row).a_number == entry.payload:
                index = self._account_audit_model.index(row, 0)
                self.account_audit_table.scrollTo(index)
                outline(self.account_audit_table, index)
                self._search_feedback(f"只读定位 A{entry.payload}，未选择或应用决定。")
                return
        self._search_feedback("当前主档没有此账号，请重新搜索。")

    def _locate_task_from_command(self, entry: SearchMatch) -> None:
        identity = entry.identity
        if not isinstance(identity, FileIdentity) or not SearchIndex(self.controller.paths).is_current(entry):
            self._search_feedback("任务已移走、删除或变化，请重新搜索；未定位。")
            return
        self.navigate_to_page_label("下载队列")
        for row in range(self.task_list.count()):
            item = self.task_list.item(row)
            path = Path(str(item.data(Qt.ItemDataRole.UserRole) or ""))
            if path.absolute() == identity.path:
                self.task_list.scrollToItem(item)
                indicator = outline(self.task_list, self.task_list.model().index(row, 0))
                self._task_search_notice.setText(f"搜索定位：{entry.title}.json · 仅短暂描边第 {row + 1} 行，勾选和业务高亮保持原状。")
                self._task_search_notice.show()
                indicator.cleared.connect(self._task_search_notice.hide)
                self._search_feedback(f"只读定位 {entry.title}；原有勾选、业务高亮和顺序保持不变。")
                return
        self._search_feedback("该任务文件存在，但列表尚未显示。请手动刷新任务列表，再重新搜索。")

    def _locate_log_from_command(self, entry):
        if not SearchIndex(self.controller.paths).is_current(entry):
            self._search_feedback("日志已变化、移走或不可读，请重新搜索。")
            return
        if self._search_log_preference.checked:
            self.navigate_to_page_label("日志定位")
            self.log_locator_page.locate(entry.payload)
            return
        source = entry.payload.source_id
        if source == "download":
            self.navigate_to_page_label("结果看板")
            self._point_to_widget(self.dashboard_task_selector)
        elif source == "manager":
            self.navigate_to_page_label("总览")
            self.modern_overview.set_diagnostics_expanded(True)
            self._point_to_widget(self.refresh_status_button)
        elif source == "collector":
            self.navigate_to_page_label("账号采集")
            self._point_to_widget(self.collector_output)
        elif source in ("refresh", "cleanup"):
            self.navigate_to_page_label("截图与索引")
            presenter = getattr(self, "_post_page_presenter", None)
            target = presenter.reveal_index_output() if presenter is not None else self.post_output
            self._point_to_widget(target)
        elif source == "native":
            self.navigate_to_page_label("下载队列")
            button = next((b for b in self.tabs.currentWidget().findChildren(QPushButton)
                           if b.text() == "打开下载器日志"), None)
            self._point_to_widget(button)

    def _on_modern_route_requested(self, route: str) -> None:
        prefix = "page:"
        if not route.startswith(prefix):
            return
        slug = route.removeprefix(prefix)
        for index in range(self.tabs.count()):
            if self._route_for_index(index) == f"page:{slug}":
                if index != self.tabs.currentIndex():
                    # setCurrentIndex can lay out the new page before it
                    # emits currentChanged. Give this work a head start.
                    note_page_change()
                self.tabs.setCurrentIndex(index)
                return

    def _on_legacy_tab_changed_for_shell(self, index: int) -> None:
        if hasattr(self, "modern_sidebar") and 0 <= index < self.tabs.count():
            self.modern_sidebar.set_current_route(self._route_for_index(index))
        if hasattr(self, "modern_header"):
            is_overview = index == 0
            status = self.modern_header.status_summary
            status.center_icon_text = is_overview
            status.update()
            toggle = self.modern_header.theme_button
            toggle.setProperty("v11OverviewActive", is_overview)
            toggle.style().unpolish(toggle)
            toggle.style().polish(toggle)
        if index == 0 and hasattr(self, "modern_overview"):
            self.modern_overview.activate()
        if index == getattr(self, "audit_tab_index", -1):
            self._refresh_account_master()
        if hasattr(self, "log_locator_page") and self.tabs.widget(index) is self.log_locator_page:
            self.log_locator_page.refresh()

    def _sync_responsive_shell(self) -> None:
        if not hasattr(self, "modern_sidebar"):
            return
        width = self.width()
        self.modern_sidebar.set_collapsed(width < 1050)
        self.modern_header.set_compact(width < 1120)
        if hasattr(self, "activity_center"):
            self.activity_center.fit_parent()
        if hasattr(self, "_control_density"):
            self._control_density.set_width(width)
        if hasattr(self, "modern_overview"):
            self.modern_overview.set_viewport_width(
                self.tabs.width(), shell_width=width
            )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if hasattr(self, "modern_sidebar"):
            self._sync_responsive_shell()

    def _sync_modern_status(self) -> None:
        self._set_queue_action_active(
            self.queue_run_button,
            bool(self.queue_active and self.queue_run_source == "queue"),
        )
        """Mirror existing V0.1.6 status labels without querying backends again."""

        if not hasattr(self, "modern_header"):
            return
        if hasattr(self, "watchlist_model"):
            summary = self.watchlist_model.reminder_summary()
            self.modern_sidebar.set_badge("观察名单", summary["due"],
                                          bool(summary["overdue"] or summary["recovery"]))
        collector = getattr(self, "global_collector_status", None)
        engine = getattr(self, "global_engine_status", None)
        status_labels = getattr(self, "status_labels", {})
        self._set_header_status(
            self.modern_header.collector_status,
            collector.text() if collector is not None else "检查中",
        )
        self._set_header_status(
            self.modern_header.download_status,
            engine.text() if engine is not None else "检查中",
        )
        database = status_labels.get("database")
        volume = status_labels.get("volume")
        self._set_header_status(
            self.modern_header.database_status,
            database.text() if database is not None else "检查中",
        )
        self._set_header_status(
            self.modern_header.volume_status,
            volume.text() if volume is not None else "检查中",
        )
        self.modern_header.sync_status_summary(startup_state=self.controller.startup_state.value)
        self._sync_activity_center()

    def _activity_target(self, action_id):
        for widget, key in getattr(self, "_activity_action_ids", {}).items():
            if key == action_id:
                return widget
        ref = getattr(self, "_activity_rejection_targets", {}).get(action_id)
        return ref() if ref is not None else None

    def _activity_view(self):
        page = self.tabs.currentWidget()
        conflicts = []
        targets = set()
        for conflict in self.activity_conflicts_snapshot():
            target = self._activity_target(conflict.action_id)
            try:
                if conflict.source == "gate" and (target is None or not page.isAncestorOf(target)):
                    continue
                if target is not None and any(self.tabs.widget(i).isAncestorOf(target) for i in range(self.tabs.count())):
                    targets.add(conflict.action_id)
            except RuntimeError:
                if conflict.source == "gate":
                    continue
            conflicts.append(conflict)
        return tuple(conflicts), frozenset(targets)

    def _activity_cancellable_ids(self, snapshot):
        return frozenset(task.task_id for task in snapshot.tasks
            if task.can_cancel and (binding := self._background_bindings.get(task.task_id)) is not None
            and binding.generation == task.generation and binding.spec.dynamic_cancellation)

    def _sync_activity_center(self):
        if not hasattr(self, "activity_center"):
            return
        snapshot = self.coordinator.activity_snapshot()
        count = sum(task.state in ("RUNNING", "CANCELLING") for task in snapshot.tasks)
        self.modern_sidebar.set_activity_count(count)
        if not self.activity_center.isHidden():
            self.activity_center.fit_parent()
            conflicts, targets = self._activity_view()
            self.activity_center.set_snapshot(snapshot, conflicts, self._activity_cancellable_ids(snapshot), targets)
            self.activity_center.update_elapsed()

    def _toggle_activity_center(self):
        if self.activity_center.is_open:
            self.activity_center.dismiss()
            return
        snapshot = self.coordinator.activity_snapshot()
        conflicts, targets = self._activity_view()
        self.activity_center.set_snapshot(snapshot, conflicts, self._activity_cancellable_ids(snapshot), targets)
        self.activity_center.open()

    def _cancel_activity_task(self, task_id, generation):
        snapshot = self.coordinator.activity_snapshot()
        current = next((task for task in snapshot.tasks if task.task_id == task_id and task.generation == generation), None)
        if current is None or snapshot.is_closing or task_id not in self._activity_cancellable_ids(snapshot):
            self.statusBar().showMessage("当前任务或阶段不能取消，请等待任务结束。", 7000)
        elif not self._cancel_background(task_id):
            self.statusBar().showMessage("当前阶段不能取消，请等待任务结束。", 7000)
        self._sync_activity_center()

    def _locate_activity_action(self, action_id):
        target = self._activity_target(action_id)
        if target is None:
            self.statusBar().showMessage("原入口已不可用，请返回原页面查看。", 7000)
            return
        try:
            index = next((i for i in range(self.tabs.count()) if self.tabs.widget(i).isAncestorOf(target)), None)
            if index is None:
                return
            self.activity_center.dismiss(immediate=True)
            # Reuse the established view-only locator; never click or enable a target.
            self.tabs.setCurrentIndex(index)
            self._point_to_widget(target)
        except RuntimeError:
            self.statusBar().showMessage("原入口已不存在，请重新查看当前页面。", 7000)

    @staticmethod
    def _set_header_status(pill, value: str) -> None:
        normalised = value.strip()
        if normalised in {"正常", "未运行"}:
            kind = StatusKind.SUCCESS
        elif normalised in {"运行中", "后台监听", "批量下载"}:
            kind = StatusKind.INFO
        elif "失败" in normalised or "异常" in normalised:
            kind = StatusKind.DANGER
        elif "缺失" in normalised or "未配置" in normalised:
            kind = StatusKind.WARNING
        elif normalised in {"检查中", "未知", ""}:
            kind = StatusKind.NEUTRAL
        else:
            kind = StatusKind.INFO
        pill.set_status(value=normalised or "未知", kind=kind)
