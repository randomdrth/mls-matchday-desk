"""Night match palette. The CSS custom properties are generated from these values,
so the contrast test checks exactly what the site ships.

Status colors are reserved for verification status and are always shown with a text label.
"""

from __future__ import annotations

PALETTE: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0E1116",
        "surface": "#161B22",
        "border": "#232934",
        "text": "#E8EAED",
        "muted": "#8B94A3",
        "accent": "#38BDF8",
        "verified-fg": "#6EE7A8",
        "verified-bg": "#12301F",
        "flagged-fg": "#F87171",
        "flagged-bg": "#3A1517",
        "unsupported-fg": "#FBBF24",
        "unsupported-bg": "#3A2A0A",
    },
    "light": {
        "bg": "#F6F7F9",
        "surface": "#FFFFFF",
        "border": "#DDE1E7",
        "text": "#0E1116",
        "muted": "#4B5563",
        "accent": "#0369A1",
        "verified-fg": "#1F7A4D",
        "verified-bg": "#E3F1E9",
        "flagged-fg": "#B3261E",
        "flagged-bg": "#F8E3E1",
        # Specified as #9A6700, which is 4.11:1 on #F6EBD3 and fails WCAG AA.
        # #906000 is the nearest darker shade of the same hue that passes (4.6:1).
        "unsupported-fg": "#906000",
        "unsupported-bg": "#F6EBD3",
    },
}

# The architecture diagram sits on a light card in both modes.
DIAGRAM_CARD_BG = "#FFFFFF"

# Every (foreground, background) pair that the site uses for text, per mode.
TEXT_PAIRS: list[tuple[str, str]] = [
    ("text", "bg"),
    ("text", "surface"),
    ("muted", "bg"),
    ("muted", "surface"),
    ("accent", "bg"),
    ("accent", "surface"),
    ("verified-fg", "verified-bg"),
    ("flagged-fg", "flagged-bg"),
    ("flagged-fg", "bg"),
    ("flagged-fg", "surface"),
    ("unsupported-fg", "unsupported-bg"),
]


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def css_vars(mode: str) -> str:
    return "\n".join(f"  --{k}: {v};" for k, v in PALETTE[mode].items())
