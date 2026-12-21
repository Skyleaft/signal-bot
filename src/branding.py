"""Visual branding helpers for Discord embeds: IDX stock logos and visual progress bars."""

from __future__ import annotations

from datetime import datetime, timezone

import discord

from src.analyzer import display_ticker, normalize_idx_ticker

STOCK_LOGO_BASE_URL = "https://assets.stockbit.com/logos/companies"


def get_stock_logo_url(raw_ticker: str) -> str:
    """Return the official IDX stock logo URL for a given ticker symbol."""
    try:
        symbol = normalize_idx_ticker(raw_ticker)
        code = display_ticker(symbol)
    except Exception:
        code = raw_ticker.strip().upper().lstrip("$").removesuffix(".JK")
    code = code or "IHSG"
    return f"{STOCK_LOGO_BASE_URL}/{code}.png"


def score_bar(value: float, max_value: float, length: int = 8, positive: bool = True) -> str:
    """Render a compact Discord emoji progress bar."""
    if max_value <= 0:
        return "⬜" * length
    clamped = max(0.0, min(float(value), float(max_value)))
    filled = int(round((clamped / float(max_value)) * length))
    fill_emoji = "🟩" if positive else "🟥"
    return (fill_emoji * filled) + ("⬜" * (length - filled))


def signal_strength_bar(score: int, max_score: int, length: int = 8) -> str:
    """Render a directional strength bar for BUY/HOLD/SELL signal scores."""
    if score == 0:
        return "🟨" + ("⬜" * (length - 1))
    return score_bar(abs(score), max_score, length=length, positive=score > 0)


def apply_stock_branding(
    embed: discord.Embed,
    raw_ticker: str,
    author_label: str | None = None,
    with_thumbnail: bool = True,
    with_timestamp: bool = True,
) -> discord.Embed:
    """Attach stock logo thumbnail, author icon, and UTC timestamp to a Discord Embed."""
    logo_url = get_stock_logo_url(raw_ticker)
    try:
        code = display_ticker(normalize_idx_ticker(raw_ticker))
    except Exception:
        code = raw_ticker.strip().upper()

    if with_thumbnail:
        embed.set_thumbnail(url=logo_url)
    embed.set_author(name=author_label or f"IDX Signal • {code}", icon_url=logo_url)
    if with_timestamp:
        embed.timestamp = datetime.now(timezone.utc)
    return embed
