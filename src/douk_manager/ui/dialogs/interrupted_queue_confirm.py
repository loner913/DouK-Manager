"""Live save confirmation reusing the established queue confirmation shell."""
from PySide6.QtWidgets import QLabel, QFrame, QHBoxLayout, QVBoxLayout
from .cancel_queue_confirm import CancelQueueConfirmDialog, _label


class SaveQueueInterruptionDialog(CancelQueueConfirmDialog):
    def __init__(self, parent, read_preview):
        self.save_requested = False
        super().__init__(parent, read_preview)
        self.setWindowTitle("保存并中断当前队列")
        self.findChild(QLabel, "cancelQueueTitle").setText("保存并中断当前队列")
        self.findChild(QLabel, "cancelQueuePreserved").setText(
            "完整保存原队列后才停止当前下载器；保存失败时原流程继续。模板、主档和当前查重库不回滚。")
        self.findChild(QLabel, "cancelQueueSecondary").setText(
            "先撤销关机。确认旧下载器退出后才能插队；续跑仅在当前模板内回退10个有效账号项。")
        self.no_button.setText("继续当前下载")
        self.no_button.setFixedWidth(150)
        self.cancel_button.setText("保存并中断")
        content = self.scroll.widget()
        steps = QFrame(content); steps.setObjectName("saveInterruptionSteps")
        flow = QHBoxLayout(steps); flow.setContentsMargins(0, 0, 0, 0); flow.setSpacing(10)
        for number, title, detail in ((1, "完整保存", "保存失败不请求停止"),
                                      (2, "等待停止", "下载可能仍有进度"),
                                      (3, "归档就绪", "确认后才可插队")):
            card = QFrame(steps); card.setObjectName("saveInterruptionStep")
            column = QVBoxLayout(card); column.setContentsMargins(12, 10, 12, 10)
            column.addWidget(_label(f"{number}  {title}", "saveStepTitle", card))
            column.addWidget(_label(detail, "saveStepHint", card)); flow.addWidget(card, 1)
        content.layout().insertWidget(1, steps)
        self._apply_theme()

    def _render(self, preview):
        self._preview = preview
        self.outcome.setText("保存队列，停止当前下载")
        self.current_template.setText(f"当前模板：{preview.template or '无'}")
        self.account_progress.setText("保存期间进度可能继续；最终中断位置以确认停止后的证据为准。")
        self.cancel_button.setEnabled(preview.allowed)
        self.notice.setText(preview.reason)
        self.notice.setVisible(bool(preview.reason))

    def _request_cancel(self):
        latest = self._read_preview()
        if latest != self._preview:
            self._render(latest)
            self.notice.setText(latest.reason or "队列已变化，请核对后再次确认。")
            self.notice.show()
            return
        if latest.allowed:
            self.save_requested = True
            self.accept()

    def _fit_to_owner(self):
        super()._fit_to_owner()
        self.setFixedHeight(min(480, max(1, self._owner.height() - 80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))

    def _apply_theme(self, *_args):
        super()._apply_theme()
        from ..theme.tokens import LIGHT_THEME
        from ..theme.tokens import PageColors
        from ..icons import vector_icon
        p = self._theme.palette if self._theme else LIGHT_THEME
        dark = p.surface.upper() != "#FFFFFF"
        fg = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        bg = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        self._mark.setPixmap(vector_icon("warning",color=fg,size=22).pixmap(22,22))
        self.setStyleSheet(self.styleSheet() + f'''
QDialog#cancelQueueConfirmation QFrame#cancelQueueTarget {{background:{bg};border-color:{p.border};}}
QDialog#cancelQueueConfirmation QLabel#cancelQueueOutcome {{font-size:22px;font-weight:600;}}
QDialog#cancelQueueConfirmation QFrame#saveInterruptionSteps {{background:transparent;border:none;}}
QDialog#cancelQueueConfirmation QFrame#saveInterruptionStep {{background:{p.surface_alt};border:1px solid {p.border};border-radius:8px;}}
QDialog#cancelQueueConfirmation QLabel#saveStepTitle {{font-size:14px;font-weight:600;}}
QDialog#cancelQueueConfirmation QLabel#saveStepHint {{font-size:12px;color:{p.text_secondary};}}
QDialog#cancelQueueConfirmation QLabel#cancelQueueSecondary {{background:{bg};color:{fg};padding:10px;border-radius:8px;}}
''')
        self.setStyleSheet(self.styleSheet() + f'QDialog#cancelQueueConfirmation QPushButton#cancelQueueYes {{background:{p.surface};color:{fg};border-color:{fg};}} QDialog#cancelQueueConfirmation QLabel#cancelQueueMark {{background:{bg};}}')
