"""Unit tests for Discord embed branding helpers (stock logos and score bars)."""

from __future__ import annotations

import discord

from src.branding import (
    apply_stock_branding,
    get_stock_logo_url,
    score_bar,
    signal_strength_bar,
)


def test_get_stock_logo_url() -> None:
    assert get_stock_logo_url("bbca") == "https://assets.stockbit.com/logos/companies/BBCA.png"
    assert get_stock_logo_url("BBCA.JK") == "https://assets.stockbit.com/logos/companies/BBCA.png"
    assert get_stock_logo_url("$tlkm") == "https://assets.stockbit.com/logos/companies/TLKM.png"
    assert get_stock_logo_url("IHSG") == "https://assets.stockbit.com/logos/companies/IHSG.png"
    assert get_stock_logo_url("^JKSE") == "https://assets.stockbit.com/logos/companies/IHSG.png"


def test_score_bars() -> None:
    assert score_bar(5, 10, length=6, positive=True) == "🟩🟩🟩⬜⬜⬜"
    assert score_bar(10, 10, length=4, positive=False) == "🟥🟥🟥🟥"
    assert score_bar(0, 10, length=4) == "⬜⬜⬜⬜"

    assert signal_strength_bar(0, 10, length=5) == "🟨⬜⬜⬜⬜"
    assert signal_strength_bar(5, 10, length=4).startswith("🟩")
    assert signal_strength_bar(-5, 10, length=4).startswith("🟥")


def test_apply_stock_branding() -> None:
    embed = discord.Embed(title="Test")
    apply_stock_branding(embed, "BBRI.JK", author_label="Analisis • BBRI")
    assert embed.thumbnail.url == "https://assets.stockbit.com/logos/companies/BBRI.png"
    assert embed.author.name == "Analisis • BBRI"
    assert embed.author.icon_url == "https://assets.stockbit.com/logos/companies/BBRI.png"
    assert embed.timestamp is not None
