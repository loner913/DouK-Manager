"""Cooperative scheduling for CPU-heavy scans of cached engine logs."""
from threading import current_thread, main_thread
from time import monotonic, sleep


_PAINT_SLICE = 0.035
_paint_until = 0.0


def note_page_change():
    """Offer the next paint a brief head start. No widget or task reference."""
    global _paint_until
    _paint_until = monotonic() + _PAINT_SLICE


class LogScanBudget:
    """Give queued GUI callbacks a turn, without changing global thread settings."""

    # At a 64 KiB boundary (or an existing cancellation checkpoint), a
    # sustained scanner can otherwise reclaim the GIL on every cached read.
    def __init__(self):
        self._worker = current_thread() is not main_thread()
        self._deadline = monotonic() + 0.005

    def checkpoint(self):
        if not self._worker:
            return
        now = monotonic()
        # A route request can arrive just after this worker resumed. Do
        # not consume the rest of the scan slice while the tabs relayout.
        paint_until = _paint_until
        if now < self._deadline and now >= paint_until:
            return
        # One bounded pause per slice. Never wait for an explicit UI
        # acknowledgment: even a closed or busy UI cannot stall the scan.
        sleep(min(_PAINT_SLICE, max(0.001, paint_until - now)))
        self._deadline = monotonic() + 0.005

