"""Lazy local translation and bilingual document export."""

from .client import (
    PAIRS,
    Translation,
    TranslationError,
    TranslationSession,
    available,
    translate,
    translate_checked,
)
from .report import TranslatedPage, export_html, translate_pages

__all__ = [
    "PAIRS",
    "TranslatedPage",
    "Translation",
    "TranslationError",
    "TranslationSession",
    "available",
    "export_html",
    "translate",
    "translate_checked",
    "translate_pages",
]
