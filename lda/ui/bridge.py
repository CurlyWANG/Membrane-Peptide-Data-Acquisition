"""Delivers EventBus messages to the UI thread as queued Qt signals."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class BusBridge(QObject):
    event = Signal(str, object)

    def __init__(self, bus, parent=None):
        super().__init__(parent)
        bus.subscribe("*", self._forward)

    def _forward(self, topic, payload):
        self.event.emit(topic, payload)      # queued automatically across threads
