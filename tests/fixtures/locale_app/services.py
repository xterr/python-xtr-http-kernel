"""Locale-aware services: one working in any locale, one refusing German."""

from __future__ import annotations

from contextvars import ContextVar
from typing import override

from xtr_dependency_injection import as_service
from xtr_translation_contracts import LocaleAwareInterface


@as_service
class Greeter(LocaleAwareInterface):
    """Keeps the locale it was told in the request's own context."""

    def __init__(self) -> None:
        self._locale: ContextVar[str] = ContextVar("greeter_locale", default="none")

    @override
    def set_locale(self, locale: str) -> None:
        _ = self._locale.set(locale)

    @override
    def get_locale(self) -> str:
        return self._locale.get()


@as_service
class GermanRefusingService(LocaleAwareInterface):
    """Refuses German, so it is told the default instead."""

    def __init__(self) -> None:
        self._locale: ContextVar[str] = ContextVar("refusing_locale", default="none")

    @override
    def set_locale(self, locale: str) -> None:
        if locale == "de":
            message = f"cannot work in {locale}"
            raise ValueError(message)
        _ = self._locale.set(locale)

    @override
    def get_locale(self) -> str:
        return self._locale.get()
