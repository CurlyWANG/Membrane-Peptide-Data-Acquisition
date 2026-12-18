from dataclasses import dataclass
from typing import Literal

CommandName = Literal["connect", "start", "stop", "set_exposure", "set_gain",
                      "set_auto", "snapshot", "disconnect", "quit"]


@dataclass
class Command:
    id: int
    name: CommandName
    timeout: float
    value: object = None


@dataclass
class Reply:
    id: int
    state: str
    result: object = None
    error: str = ""
    timing: dict | None = None
    live_summary: dict | None = None
    original: tuple | None = None


@dataclass
class Heartbeat:
    state: str
    error: str = ""
    event_errors: int = 0
    first_event_error: str = ""
    live_stats: dict | None = None
    timing: dict | None = None
    live_summary: dict | None = None
