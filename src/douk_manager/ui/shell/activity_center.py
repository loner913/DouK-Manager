"""In-shell activity drawer. Data in, explicit user intents out."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import QEasingCurve, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from douk_manager.activity_reasons import Conflict, resource_labels
from douk_manager.activity_state import ActivitySnapshot
from ..theme.tokens import ThemePalette, UiMetrics


_STATES = {'RUNNING': '运行中', 'CANCELLING': '正在取消', 'SUCCEEDED': '已完成',
           'FAILED': '已失败', 'CANCELLED': '已取消'}


def _text(value, parent, name='activityText'):
    label = QLabel(value, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ActivityCenter(QFrame):
    closed = Signal()
    cancel_requested = Signal(str, int)
    locate_requested = Signal(str)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName('activityOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._signature = None
        self._cards = {}
        self._task_times = {}
        self._focus_buttons = []
        self._reduced_motion = False
        self._target_open = False
        self._reveal = 0.0
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(200)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.valueChanged.connect(self._set_reveal)
        self._motion.finished.connect(self._finish_motion)
        self.panel = QFrame(self)
        self.panel.setObjectName('activityPanel')
        self.panel.setFixedWidth(UiMetrics.STATUS_MENU_WIDTH)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(17, 16, 17, 16)
        panel_layout.setSpacing(13)
        header = QHBoxLayout()
        header.addWidget(_text('活动中心', self.panel, 'activityTitle'))
        self.summary = _text('', self.panel, 'activitySummary')
        header.addWidget(self.summary, 1)
        self.close_button = QPushButton('×', self.panel)
        self.close_button.setObjectName('activityClose')
        self.close_button.setFixedSize(28, 28)
        self.close_button.setAccessibleName('关闭活动中心')
        self.close_button.setToolTip('关闭活动中心（Esc）')
        self.close_button.clicked.connect(self.dismiss)
        header.addWidget(self.close_button)
        panel_layout.addLayout(header)
        self.scroll = QScrollArea(self.panel)
        self.scroll.setObjectName('activityScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName('activityContent')
        self.scroll.setWidget(content)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(14)
        self._sections = {}
        self._section_widgets = {}
        for key, title, empty in (
            ('refusals', '', ''),
            ('tasks', '运行中', '当前没有进行中的后台任务。'),
            ('conflicts', '等待释放 / 暂不可用', '当前页面没有已记录的不可用原因。'),
            ('recent', '最近完成 · 本次会话', '本次会话还没有已结束的后台任务。'),
        ):
            section = QWidget(content)
            layout = QVBoxLayout(section)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            heading = _text(title, section, 'activitySectionTitle')
            heading.setVisible(bool(title))
            layout.addWidget(heading)
            empty_label = _text(empty, section, 'activityMuted')
            layout.addWidget(empty_label)
            self._sections[key] = (layout, empty_label)
            self._section_widgets[key] = section
            if key == 'refusals':
                section.hide()
            content_layout.addWidget(section)
        content_layout.addStretch(1)
        panel_layout.addWidget(self.scroll, 1)
        panel_layout.addWidget(_text('不可用的操作不会排队。返回原入口后需手动重试。\n关键写入阶段不能取消；关闭程序仍按原安全流程处理。', self.panel, 'activityMuted'))
        self._escape = QShortcut(QKeySequence('Esc'), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.dismiss)
        self._tab = QShortcut(QKeySequence('Tab'), self)
        self._tab.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._tab.activated.connect(lambda: self._cycle_focus(1))
        self._backtab = QShortcut(QKeySequence('Shift+Tab'), self)
        self._backtab.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._backtab.activated.connect(lambda: self._cycle_focus(-1))
        self.hide()

    def apply_palette(self, p: ThemePalette):
        warning = QColor(p.warning)
        warning_soft = f'rgba({warning.red()}, {warning.green()}, {warning.blue()}, 18)'
        # Reuse the existing dark-theme warning text color, scoped to this drawer.
        warning_text = '#E5AD65' if QColor(p.surface).lightness() < 128 else p.warning_fg
        self.setStyleSheet(f'''
QFrame#activityOverlay {{ background: rgba(8, 19, 33, 90); }}
QFrame#activityPanel {{ background: {p.surface}; border-left: 1px solid {p.border_strong}; }}
QWidget#activityContent, QScrollArea#activityScroll {{ background: {p.surface}; border: none; }}
QLabel#activityText {{ color: {p.text_primary}; font-size: 13px; background: transparent; border: none; }}
QLabel#activityTitle {{ color: {p.text_primary}; font-size: 15px; font-weight: 600; background: transparent; }}
QLabel#activitySummary, QLabel#activityMuted {{ color: {p.text_muted}; font-size: 12px; background: transparent; border: none; }}
QLabel#activitySectionTitle {{ color: {p.text_muted}; font-size: 12px; font-weight: 600; background: transparent; }}
QLabel#activityState {{ color: {p.info_fg}; font-size: 12px; background: transparent; }}
QFrame#activityCard {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px; }}
QFrame#activityConflictCard {{ background: {warning_soft}; border: 1px solid {p.warning}; border-radius: 10px; }}
QFrame#activityConflictCard QLabel#activityText, QFrame#activityConflictCard QLabel#activityMuted {{ color: {warning_text}; }}
QPushButton#activityAction, QPushButton#activityClose {{ background: {p.surface}; color: {p.text_secondary}; border: 1px solid {p.border_strong}; border-radius: 6px; padding: 4px 8px; font-size: 12px; min-height: 20px; }}
QPushButton#activityAction:hover, QPushButton#activityClose:hover {{ background: {p.surface_hover}; }}
QPushButton#activityAction:focus, QPushButton#activityClose:focus {{ border: 1px solid {p.primary}; }}
QPushButton#activityAction:disabled {{ color: {p.text_muted}; border-color: {p.border}; }}
QPushButton#activityClose {{ padding: 0; min-height: 0; font-size: 18px; border-color: {p.border_icon}; }}
QPushButton#activityClose:hover {{ border-color: {p.border_icon_hover}; }}
QProgressBar#activityProgress {{ border: none; background: {p.surface_hover}; border-radius: 3px; min-height: 7px; max-height: 7px; }}
QProgressBar#activityProgress::chunk {{ background: {p.primary}; border-radius: 3px; }}
''')

    def fit_parent(self):
        self.setGeometry(self.parentWidget().rect())
        self._place_panel()

    @property
    def is_open(self):
        return self._target_open and not self.isHidden()

    @property
    def is_animating(self):
        return self._motion.state() == QVariantAnimation.State.Running

    def _place_panel(self):
        width = min(UiMetrics.STATUS_MENU_WIDTH, self.width())
        self.panel.setFixedWidth(width)
        self.panel.setGeometry(self.width() - round(width * self._reveal), 0, width, self.height())

    def _set_reveal(self, value):
        self._reveal = min(1.0, max(0.0, float(value)))
        self._place_panel()

    def set_reduced_motion(self, enabled):
        self._reduced_motion = bool(enabled)
        if self._reduced_motion and self.is_animating:
            self._motion.stop()
            self._finish_motion()

    def _animate_to_target(self, immediate=False):
        self._motion.stop()
        target = 1.0 if self._target_open else 0.0
        if immediate or self._reduced_motion or self._reveal == target:
            self._finish_motion()
            return
        self._motion.setStartValue(self._reveal)
        self._motion.setEndValue(target)
        self._motion.start()

    def _finish_motion(self):
        self._set_reveal(1.0 if self._target_open else 0.0)
        if not self._target_open and not self.isHidden():
            self.hide()
            self.closed.emit()

    def open(self):
        self.fit_parent()
        was_open = self.is_open
        self._target_open = True
        self.show()
        self.raise_()
        self.close_button.setFocus(Qt.FocusReason.PopupFocusReason)
        if not was_open:
            self._animate_to_target()

    def dismiss(self, *, immediate=False):
        if not self.isHidden():
            if not self._target_open and not immediate:
                return
            self._target_open = False
            self._animate_to_target(immediate)

    def hideEvent(self, event):
        self._motion.stop()
        self._target_open = False
        self._set_reveal(0.0)
        # A parent's hide leaves a child's explicit hidden flag unset. Without
        # this, restoring the owner would show a shade with its panel offscreen.
        if not self.isHidden():
            self.hide()
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if event.position().x() < self.panel.x():
            self.dismiss()
        event.accept()

    def _cycle_focus(self, step):
        buttons = [self.close_button] + [button for button in self._focus_buttons if button.isVisible() and button.isEnabled()]
        focus = QApplication.focusWidget()
        index = buttons.index(focus) if focus in buttons else 0
        buttons[(index + step) % len(buttons)].setFocus(Qt.FocusReason.TabFocusReason)

    def _card(self, key, parent, conflict=False):
        if key not in self._cards:
            frame = QFrame(parent)
            frame.setObjectName('activityConflictCard' if conflict else 'activityCard')
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(12, 11, 12, 11)
            layout.setSpacing(7)
            frame.title = _text('', frame)
            frame.detail = _text('', frame, 'activityMuted')
            layout.addWidget(frame.title)
            layout.addWidget(frame.detail)
            frame.actions = QHBoxLayout()
            layout.addLayout(frame.actions)
            frame.action_signature = None
            self._cards[key] = frame
        return self._cards[key]

    @staticmethod
    def _set_text(label, value):
        if label.text() != value:
            label.setText(value)

    def _button(self, card, title, callback):
        button = QPushButton(title, card)
        button.setObjectName('activityAction')
        button.clicked.connect(callback)
        card.actions.addWidget(button)
        self._focus_buttons.append(button)
        return button

    def set_snapshot(self, snapshot: ActivitySnapshot, conflicts: tuple[Conflict, ...],
                     cancellable_ids: frozenset[str], target_ids: frozenset[str]):
        signature = (snapshot, conflicts, cancellable_ids, target_ids)
        if signature == self._signature:
            return False
        self._signature = signature
        active = tuple(task for task in snapshot.tasks if task.state in ('RUNNING', 'CANCELLING'))
        active_by_id = {task.task_id: task for task in active}
        self._set_text(self.summary, f'{len(active)} 项进行中')
        self._focus_buttons = []
        desired = {'refusals': [], 'tasks': [], 'conflicts': [], 'recent': []}
        self._task_times = {}
        for task in active:
            key = ('tasks', task.task_id, task.generation)
            card = self._card(key, self.scroll.widget())
            if not hasattr(card, 'progress'):
                card.progress = _text('', card)
                card.bar = QProgressBar(card)
                card.bar.setObjectName('activityProgress')
                card.bar.setTextVisible(False)
                card.layout().insertWidget(2, card.progress)
                card.layout().insertWidget(3, card.bar)
                card.elapsed = _text('', card, 'activityMuted')
                card.actions.addWidget(card.elapsed, 1)
                card.cancel = self._button(card, '取消任务', lambda checked=False, i=task.task_id, g=task.generation: self.cancel_requested.emit(i, g))
            else:
                self._focus_buttons.append(card.cancel)
            self._set_text(card.title, f'{_STATES[task.state]} · {task.title}')
            self._set_text(card.detail, '、'.join(resource_labels(task.resource_keys)) or '未声明占用资源')
            allowed = task.task_id in cancellable_ids and task.can_cancel and not snapshot.is_closing
            card.cancel.setEnabled(allowed)
            card.cancel.setToolTip('请求取消此任务' if allowed else '当前阶段不能在活动中心取消此任务。')
            progress = task.progress
            if progress is None:
                self._set_text(card.progress, '正在取消，请等待收尾。' if task.state == 'CANCELLING' else '尚无进度信息。')
                card.bar.hide()
            else:
                known = (progress.current is not None and progress.total is not None
                         and 0 <= progress.current <= progress.total and progress.total > 0)
                message = progress.message or '正在处理。'
                if progress.current is not None and progress.total is not None:
                    message += f'  {progress.current} / {progress.total}'
                self._set_text(card.progress, message)
                card.bar.setVisible(known)
                if known:
                    card.bar.setRange(0, progress.total)
                    card.bar.setValue(progress.current)
            self._task_times[task.task_id] = (task.started_at, card.elapsed)
            desired['tasks'].append((key, card))
        for conflict in conflicts:
            key = ('conflicts', conflict.source, conflict.action_id)
            card = self._card(key, self.scroll.widget(), True)
            prefix = '上次校验' if conflict.source == 'validation' else '操作已被拒绝' if conflict.source == 'rejection' else '暂不可用'
            self._set_text(card.title, f'{prefix} · {conflict.blocked_action}')
            self._set_text(card.detail, conflict.reason_text + '\n' + conflict.unlock_hint)
            blockers = tuple(active_by_id[i] for i in conflict.blocking_task_ids
                             if i in active_by_id and i in cancellable_ids and active_by_id[i].can_cancel and not snapshot.is_closing)
            actions = (tuple((t.task_id, t.generation) for t in blockers), conflict.action_id in target_ids)
            if actions != card.action_signature:
                while card.actions.count():
                    item = card.actions.takeAt(0)
                    if item.widget():
                        item.widget().deleteLater()
                card.action_buttons = []
                for blocker in blockers if len(blockers) == 1 else ():
                    # Keep long task names in the wrapped description, not in an unbounded button.
                    button = self._button(card, '取消占用任务', lambda checked=False, i=blocker.task_id, g=blocker.generation: self.cancel_requested.emit(i, g))
                    button.setToolTip('请求取消「' + blocker.title + '」')
                    card.action_buttons.append(button)
                if len(blockers) > 1:
                    first_key = ('tasks', blockers[0].task_id, blockers[0].generation)
                    card.action_buttons.append(self._button(card, '查看占用任务',
                        lambda checked=False, k=first_key: self.scroll.ensureWidgetVisible(self._cards[k]) if k in self._cards else None))
                if conflict.action_id in target_ids:
                    card.action_buttons.append(self._button(card, '返回原入口', lambda checked=False, i=conflict.action_id: self.locate_requested.emit(i)))
                card.action_signature = actions
            else:
                self._focus_buttons.extend(getattr(card, 'action_buttons', ()))
            desired['refusals' if conflict.source == 'rejection' else 'conflicts'].append((key, card))
        for record in snapshot.recent:
            key = ('recent', record.task_id, record.generation)
            card = self._card(key, self.scroll.widget())
            self._set_text(card.title, f'{_STATES.get(record.result, "已结束")} · {record.action}')
            count = '未知' if record.target_count is None else str(record.target_count)
            text = record.finished_at.astimezone().strftime('%m-%d %H:%M') + f' · 目标数量：{count}'
            if record.evidence_ref:
                text += '\n证据：' + record.evidence_ref
            self._set_text(card.detail, text)
            desired['recent'].append((key, card))
        wanted = {key for section in desired.values() for key, _ in section}
        for key in tuple(self._cards):
            if key not in wanted:
                self._cards.pop(key).deleteLater()
        for section, entries in desired.items():
            layout, empty = self._sections[section]
            self._section_widgets[section].setVisible(section != 'refusals' or bool(entries))
            empty.setVisible(section != 'refusals' and not entries)
            for index, (_, card) in enumerate(entries, 2):
                if layout.indexOf(card) != index:
                    layout.insertWidget(index, card)
        self._focus_buttons = [card.actions.itemAt(index).widget()
            for entries in desired.values() for _, card in entries
            for index in range(card.actions.count())
            if isinstance(card.actions.itemAt(index).widget(), QPushButton)]
        self.update_elapsed()
        return True

    def update_elapsed(self, now=None):
        now = now or datetime.now(timezone.utc)
        for started, label in self._task_times.values():
            seconds = max(0, int((now - started).total_seconds()))
            self._set_text(label, f'{seconds // 60:02d}:{seconds % 60:02d}')
