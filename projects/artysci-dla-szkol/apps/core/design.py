"""Design tokens (US-12.1, D143): read the colour tokens from `static/core/tokens.css` and check
the documented text/background pairs against WCAG 2.1 AA. Used by the contrast test and shown on
the component page (`/_styleguide/`, DEBUG only)."""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from django.conf import settings

TOKENS_CSS = Path(settings.BASE_DIR) / "static" / "core" / "tokens.css"

TEXT = 4.5  # WCAG 1.4.3, normal text
LARGE = 3.0  # WCAG 1.4.3 large text, 1.4.11 UI borders and focus indicators

_TOKEN = re.compile(r"--(color-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;")


@dataclass(frozen=True)
class Pair:
    foreground: str
    background: str
    minimum: float
    usage: str


# Every pair a component draws. Foreground first; `minimum` is TEXT for text, LARGE for large
# text, borders of controls and the focus ring.
PAIRS: tuple[Pair, ...] = (
    Pair("ink", "bg", TEXT, "tekst na stronie"),
    Pair("ink", "surface", TEXT, "tekst na tle wyróżnionym, wiersze tabeli, pusty stan"),
    Pair("ink-muted", "bg", TEXT, "podpowiedzi, metadane"),
    Pair("ink-muted", "surface", TEXT, "metadane na tle wyróżnionym"),
    Pair("secondary", "bg", TEXT, "linki, przycisk drugorzędny i tekstowy"),
    Pair("secondary-hover", "bg", TEXT, "link po najechaniu"),
    Pair("secondary", "secondary-soft", TEXT, "odznaka, przycisk po najechaniu"),
    Pair("secondary-hover", "secondary-soft", TEXT, "przycisk drugorzędny po najechaniu"),
    Pair("secondary", "surface", TEXT, "linki w stopce"),
    Pair("secondary-hover", "surface", TEXT, "link w stopce po najechaniu"),
    Pair("bg", "ink", TEXT, "link „Przejdź do treści”"),
    Pair("on-accent", "accent", TEXT, "przycisk główny"),
    Pair("on-accent", "accent-hover", TEXT, "przycisk główny po najechaniu"),
    Pair("ink", "accent-soft", TEXT, "odznaka z akcentem, inicjał na karcie katalogu"),
    Pair("on-secondary", "secondary", TEXT, "bieżąca strona, ukończony krok"),
    Pair("on-danger", "danger", TEXT, "przycisk niebezpieczny"),
    Pair("on-danger", "danger-hover", TEXT, "przycisk niebezpieczny po najechaniu"),
    Pair("danger", "bg", TEXT, "błąd pola"),
    Pair("danger", "danger-soft", TEXT, "tytuł komunikatu o błędzie, odznaka"),
    Pair("ink", "danger-soft", TEXT, "treść komunikatu o błędzie"),
    Pair("success", "success-soft", TEXT, "tytuł komunikatu o sukcesie, odznaka"),
    Pair("ink", "success-soft", TEXT, "treść komunikatu o sukcesie"),
    Pair("success", "bg", TEXT, "oznaczenie „zweryfikowany” w katalogu"),
    Pair("warning", "warning-soft", TEXT, "tytuł ostrzeżenia, odznaka"),
    Pair("ink", "warning-soft", TEXT, "treść ostrzeżenia"),
    Pair("info", "info-soft", TEXT, "tytuł informacji"),
    Pair("ink", "info-soft", TEXT, "treść informacji"),
    Pair("on-disabled", "disabled", TEXT, "wyłączony przycisk i pole"),
    Pair("border", "bg", LARGE, "obramowanie pól i paginacji"),
    Pair("border", "surface", LARGE, "obramowanie pustego stanu"),
    Pair("danger", "bg", LARGE, "obramowanie błędnego pola"),
    Pair("accent-edge", "bg", LARGE, "obramowanie bieżącego kroku, bieżąca pozycja menu"),
    Pair("focus", "bg", LARGE, "obwódka fokusu"),
    Pair("focus", "surface", LARGE, "obwódka fokusu na tle wyróżnionym"),
)


@cache
def colour_tokens(path: Path = TOKENS_CSS) -> dict[str, str]:
    """`{"ink": "#1b2430", ...}` from the `--color-*` hex declarations of tokens.css."""
    found = _TOKEN.findall(path.read_text())
    return {name.removeprefix("color-"): value.lower() for name, value in found}


def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(first: str, second: str) -> float:
    """WCAG 2.1 contrast ratio of two `#rrggbb` colours (1.0 to 21.0)."""
    darker, lighter = sorted((_luminance(first), _luminance(second)))
    return (lighter + 0.05) / (darker + 0.05)


@dataclass(frozen=True)
class Checked:
    pair: Pair
    foreground: str
    background: str
    ratio: float

    @property
    def passes(self) -> bool:
        return self.ratio >= self.pair.minimum


def contrast_report(tokens: dict[str, str] | None = None) -> list[Checked]:
    """Every documented pair with its colours and ratio (rounded down to 2 places, so a pair
    shown as 4.50 really is at least 4.5). A missing token raises KeyError."""
    tokens = colour_tokens() if tokens is None else tokens
    report = []
    for pair in PAIRS:
        fg, bg = tokens[pair.foreground], tokens[pair.background]
        ratio = int(contrast_ratio(fg, bg) * 100) / 100
        report.append(Checked(pair, fg, bg, ratio))
    return report
