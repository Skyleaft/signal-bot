"""Unit tests for interactive Discord UI button views."""

from __future__ import annotations

import asyncio

import discord

from src.storage import BotStorage
from src.views import (
    BSJPActionView,
    MacroActionView,
    PortfolioActionView,
    StockActionView,
)


def _dummy_embed(*args, **kwargs) -> discord.Embed:
    return discord.Embed(title="Dummy")


def test_stock_action_view_buttons() -> None:
    storage = BotStorage(":memory:")

    async def _run() -> None:
        view = StockActionView(storage, "BBCA.JK", build_analysis_embed_fn=_dummy_embed)
        labels = [item.label for item in view.children if isinstance(item, discord.ui.Button)]
        assert "Watchlist" in labels
        assert "Cek Aman" in labels
        assert "Berita" in labels
        assert "Dividen" in labels
        assert "Simulasi Beli 1 Lot" in labels
        assert "Refresh" in labels
        assert view.quick_buy_btn.disabled is False
        assert view.dividend_btn.disabled is False

        ihsg_view = StockActionView(storage, "IHSG", build_analysis_embed_fn=_dummy_embed)
        assert ihsg_view.quick_buy_btn.disabled is True
        assert ihsg_view.dividend_btn.disabled is True

    try:
        asyncio.run(_run())
    finally:
        storage.close()


def test_bsjp_portfolio_and_macro_views() -> None:
    storage = BotStorage(":memory:")

    async def _run() -> None:
        bsjp_view = BSJPActionView(storage, "BRIS.JK", build_analysis_embed_fn=_dummy_embed)
        assert bsjp_view.analyze_btn.label == "Analisis BRIS"
        assert bsjp_view.watchlist_btn.label == "Watchlist BRIS"
        assert bsjp_view.buy_btn.label == "Beli 1 Lot BRIS"

        pf_view = PortfolioActionView(storage, user_id=1, display_name="Tester", build_eod_embed_fn=_dummy_embed)
        pf_labels = [item.label for item in pf_view.children if isinstance(item, discord.ui.Button)]
        assert "Order Limit" in pf_labels
        assert "Riwayat" in pf_labels
        assert "Refresh EOD" in pf_labels

        macro_view = MacroActionView()
        macro_labels = [item.label for item in macro_view.children if isinstance(item, discord.ui.Button)]
        assert "Refresh Makro" in macro_labels

    try:
        asyncio.run(_run())
    finally:
        storage.close()
