"""How far two colours are apart, as the web's accessibility rules (WCAG) work it out:
1 is the same colour, 21 black on white. Text needs TEXT, and so does small text here."""

from __future__ import annotations

TEXT = 4.5


def _light(colour: str) -> float:
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one: str, other: str) -> float:
    low, high = sorted((_light(one), _light(other)))
    return (high + 0.05) / (low + 0.05)


def over(colour: str, ground: str, alpha: float) -> str:
    """What a see-through colour looks like on another."""
    return "#" + "".join(f"{round(int(colour[i:i + 2], 16) * alpha + int(ground[i:i + 2], 16) * (1 - alpha)):02X}"
                         for i in (1, 3, 5))
