"""Bilingual report labels. Experiment names, notes and file paths are literal data."""
from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class Phrase:
    zh: str
    en: str


def h(value):
    if isinstance(value, Phrase):
        return f'<span data-en="{escape(value.en)}">{escape(value.zh)}</span>'
    return escape(str(value)) if value is not None else ""


def ui(zh, en):
    return h(Phrase(zh, en))
