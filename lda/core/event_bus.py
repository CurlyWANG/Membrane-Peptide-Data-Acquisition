"""Minimal thread-safe publish/subscribe bus.

Callbacks run in the publisher's thread. The UI subscribes through a Qt bridge that
re-emits events as queued signals, so engines never touch widgets directly.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self):
        self._subs: dict[str, list[Callable[[str, Any], None]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, topic: str, callback: Callable[[str, Any], None]) -> None:
        """Subscribe to a topic; topic '*' receives everything."""
        with self._lock:
            self._subs[topic].append(callback)

    def publish(self, topic: str, payload: Any = None) -> None:
        with self._lock:
            targets = list(self._subs.get(topic, ())) + list(self._subs.get("*", ()))
        for cb in targets:
            try:
                cb(topic, payload)
            except Exception:  # a faulty subscriber must never break an engine
                log.exception("Event subscriber failed for %s", topic)
