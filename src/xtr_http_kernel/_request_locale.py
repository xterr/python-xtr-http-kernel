"""What the locale listeners and the route locale share: where a request keeps its locale."""

from __future__ import annotations

import re
from typing import Final

__all__ = ["LOCALE_AWARE_TAG", "LOCALE_KEY", "MAX_LOCALE_LENGTH", "VARY_KEY", "is_valid_locale"]

LOCALE_KEY: Final = "locale"
"""Where a request's locale is kept, on the per-request state bag."""

VARY_KEY: Final = "_vary_by_language"
"""Set on the state bag when the response depends on the ``Accept-Language`` header."""

LOCALE_AWARE_TAG: Final = "kernel.locale_aware"
"""The tag every service told the request's locale carries."""

MAX_LOCALE_LENGTH: Final = 35
"""The longest locale a request may name.

A fallback chain grows by one locale per subtag, so a request must not be able
to make it as long as it likes; 35 holds any real tag with script, region and
a variant.
"""

_LOCALE: Final = re.compile(r"[A-Za-z0-9@_.\-]+")


def is_valid_locale(locale: str) -> bool:
    """Return whether ``locale`` may be used: short enough, and made of locale characters only."""
    return len(locale) <= MAX_LOCALE_LENGTH and _LOCALE.fullmatch(locale) is not None
