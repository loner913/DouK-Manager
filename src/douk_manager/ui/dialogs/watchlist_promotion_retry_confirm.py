"""C3 reuses the approved promotion presentation for an explicit retry."""

from pathlib import Path

from PySide6.QtWidgets import QLabel, QWidget

from douk_manager.core.watchlist_promotion import PromotionPreview
from douk_manager.ui.dialogs.watchlist_promotion_confirm import WatchlistPromotionConfirmDialog


class WatchlistPromotionRetryConfirmDialog(WatchlistPromotionConfirmDialog):
    def __init__(self, parent: QWidget, preview: PromotionPreview, master_path: Path, excel_path: Path):
        super().__init__(parent, preview, master_path, excel_path)
        self.setObjectName("watchlistPromotionRetryConfirmation")
        self.setWindowTitle("明确重试观察账号转正")
        self._shade.setObjectName("watchlistPromotionRetryConfirmationShade")
        self.findChild(QLabel, "watchlistPromotionTitle").setText("明确重试观察账号转正")
        self.outcome.setText("将重试 1 个观察账号的转正")
        self.target_label.setText("本操作会重新执行一次正式双文件事务。")
        self.findChild(QLabel, "watchlistPromotionState").setText("转正待恢复 → 已转正（成功后）")
        self.files_caption.setText("本次重试的正式写入目标")
        self.notice.setText(f"预览自动检查：正式主档与 Excel 均未发现 {self.w_identifier} 对应账号。\n执行前将再次自动检查，请确认是否重试一次。")
        self.findChild(QLabel, "watchlistPromotionPreserved").setText("本次只重试一次，不会自动循环重试；保留原 W 编号。")
        self.no_button.setText("取消重试")
        self.promote_button.setText("重试 1 个观察账号")
        self.findChild(type(self.no_button), "watchlistPromotionClose").setAccessibleName("关闭确认并取消重试转正")
        self._apply_theme()
        self._fit_to_owner()

    @property
    def retry_requested(self) -> bool:
        return self.promotion_requested

    def _apply_theme(self, *_args) -> None:
        super()._apply_theme(*_args)
        self.setStyleSheet(self.styleSheet().replace(
            "QDialog#watchlistPromotionConfirmation", "QDialog#watchlistPromotionRetryConfirmation"
        ))
