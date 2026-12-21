"""Unit tests for beginner IDX trading helpers, paper trading, and trade journal."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.analyzer import StockDataError, evaluate_signal
from src.beginner import (
    build_plain_summary,
    calculate_avg_down,
    calculate_fee_and_bep,
    evaluate_safety_check,
    lookup_glossary,
)
from src.storage import BotStorage


def _make_ohlcv(prices: list[float], volumes: list[float]) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=len(prices), freq="B")
    close = np.array(prices, dtype=float)
    return pd.DataFrame(
        {
            "Open": np.roll(close, 1),
            "High": close * 1.015,
            "Low": close * 0.985,
            "Close": close,
            "Volume": np.array(volumes, dtype=float),
        },
        index=dates,
    )


def test_lookup_glossary() -> None:
    res = lookup_glossary("bsjp")
    assert res is not None
    assert res[0] == "BSJP"
    assert "Beli Sore Jual Pagi" in res[1]

    sub = lookup_glossary("dividend trap")
    assert sub is not None
    assert sub[0] == "DIVIDEND_TRAP"

    assert lookup_glossary("istilah_tidak_ada_xyz") is None


def test_calculate_fee_and_bep() -> None:
    res = calculate_fee_and_bep(entry_price=1000, exit_price=1000, lots=10)
    assert res.shares == 1000
    assert res.net_pnl_rp < 0  # Same buy/sell price loses broker fees
    assert res.bep_tick >= res.bep_exact
    assert res.bep_tick > 1000

    profit = calculate_fee_and_bep(entry_price=1000, exit_price=1050, lots=10)
    assert profit.net_pnl_rp > 0

    with pytest.raises(StockDataError):
        calculate_fee_and_bep(entry_price=0, exit_price=1000, lots=10)


def test_calculate_avg_down() -> None:
    res = calculate_avg_down(current_lots=10, current_avg=1000, add_lots=10, add_price=800)
    assert res.total_lots == 20
    assert 895 < res.new_avg < 910
    assert res.new_bep_tick > res.new_avg
    assert res.loss_after_pct > res.loss_before_pct  # Loss % becomes less negative

    with pytest.raises(StockDataError):
        calculate_avg_down(current_lots=0, current_avg=1000, add_lots=5, add_price=800)


def test_safety_check_and_plain_summary() -> None:
    # Illiquid downtrend stock -> BERISIKO
    down_prices = [2000.0 - i * 15 for i in range(45)]
    down_df = _make_ohlcv(down_prices, volumes=[10_000] * len(down_prices))
    down_analysis = evaluate_signal(down_df, symbol="XXXX.JK")
    summary = build_plain_summary(down_analysis)
    assert "XXXX" in summary
    report = evaluate_safety_check(down_analysis)
    assert report.rating == "BERISIKO"
    assert report.passed_count <= 3

    # Liquid healthy uptrend -> AMAN or HATI-HATI (not BERISIKO)
    base = [5000.0 - i * 10 for i in range(30)]
    rally = [base[-1] + i * 25 for i in range(1, 25)]
    up_prices = base + rally
    up_df = _make_ohlcv(up_prices, volumes=[2_000_000] * len(up_prices))
    up_analysis = evaluate_signal(up_df, symbol="BBCA.JK")
    up_summary = build_plain_summary(up_analysis)
    assert "BBCA" in up_summary
    up_report = evaluate_safety_check(up_analysis)
    assert up_report.rating in {"AMAN", "HATI-HATI"}
    assert up_report.total_checks == 6


def test_paper_trading_storage() -> None:
    storage = BotStorage(":memory:")
    try:
        storage.reset_paper_account(1, modal=10_000_000)
        pf = storage.get_paper_portfolio(1)
        assert pf.cash == 10_000_000
        assert pf.positions == []

        buy_tx = storage.paper_buy(1, "BBCA.JK", lots=5, price=1000)
        assert buy_tx.side == "BUY"
        assert buy_tx.total > 500_000  # Includes buy fee

        # Average up/down second buy
        storage.paper_buy(1, "BBCA.JK", lots=5, price=1100)
        pf2 = storage.get_paper_portfolio(1)
        assert len(pf2.positions) == 1
        assert pf2.positions[0].lots == 10

        # Cannot sell more than owned
        with pytest.raises(ValueError):
            storage.paper_sell(1, "BBCA.JK", lots=20, price=1200)

        # Cannot buy beyond available cash
        with pytest.raises(ValueError):
            storage.paper_buy(1, "BBCA.JK", lots=500, price=5000)

        sell_tx = storage.paper_sell(1, "BBCA.JK", lots=10, price=1200)
        assert sell_tx.side == "SELL"
        assert sell_tx.realized_pnl is not None and sell_tx.realized_pnl > 0

        pf3 = storage.get_paper_portfolio(1)
        assert pf3.positions == []
        assert pf3.cash > 10_000_000

        txs = storage.get_paper_transactions(1)
        assert len(txs) == 3

        storage.reset_paper_account(1, modal=50_000_000)
        assert storage.get_paper_portfolio(1).cash == 50_000_000
        assert storage.get_paper_transactions(1) == []
    finally:
        storage.close()


def test_trading_journal_storage() -> None:
    storage = BotStorage(":memory:")
    try:
        e1 = storage.add_journal_entry(1, "BBCA.JK", entry_price=9000, exit_price=9500, lots=2, reason="Breakout")
        e2 = storage.add_journal_entry(1, "TLKM.JK", entry_price=3000, exit_price=2850, lots=5, reason="Cut loss")

        assert e1.pnl_rp > 0
        assert e2.pnl_rp < 0

        entries = storage.get_journal_entries(1)
        assert len(entries) == 2

        stats = storage.get_journal_stats(1)
        assert stats.total_trades == 2
        assert stats.winning_trades == 1
        assert stats.losing_trades == 1
        assert stats.win_rate_pct == 50.0

        assert storage.delete_journal_entry(e1.id, 1) is True
        assert len(storage.get_journal_entries(1)) == 1
    finally:
        storage.close()


def test_paper_limit_orders_and_snapshots() -> None:
    storage = BotStorage(":memory:")
    try:
        storage.reset_paper_account(10, modal=10_000_000)

        # Limit BUY @ 1000 for 10 lots (~1M)
        o_buy = storage.place_limit_order(10, 999, "TLKM.JK", "BUY", lots=10, limit_price=1000.0)
        assert o_buy.status == "OPEN"

        # Market price above limit -> no fill
        assert storage.match_limit_orders({"TLKM.JK": 1050.0}) == []
        assert len(storage.get_open_orders()) == 1

        # Market price drops below limit -> fills at better price (980)
        outcomes = storage.match_limit_orders({"TLKM.JK": 980.0})
        assert len(outcomes) == 1
        filled_order, tx, err = outcomes[0]
        assert err is None
        assert filled_order.status == "FILLED"
        assert filled_order.filled_price == 980.0
        assert tx is not None and tx.side == "BUY"

        # Cannot place limit sell for more lots than owned
        with pytest.raises(ValueError):
            storage.place_limit_order(10, 999, "TLKM.JK", "SELL", lots=20, limit_price=1200.0)

        # Limit SELL @ 1100 for 10 lots
        o_sell = storage.place_limit_order(10, 999, "TLKM.JK", "SELL", lots=10, limit_price=1100.0)
        assert storage.match_limit_orders({"TLKM.JK": 1050.0}) == []

        sell_outcomes = storage.match_limit_orders({"TLKM.JK": 1120.0})
        assert len(sell_outcomes) == 1
        s_order, s_tx, s_err = sell_outcomes[0]
        assert s_err is None
        assert s_order.status == "FILLED"
        assert s_order.filled_price == 1120.0
        assert s_tx is not None and s_tx.realized_pnl is not None and s_tx.realized_pnl > 0

        # Cancel an open order
        o_cancel = storage.place_limit_order(10, 999, "BBRI.JK", "BUY", lots=2, limit_price=4000.0)
        assert storage.cancel_limit_order(o_cancel.id, 10) is True
        assert storage.cancel_limit_order(o_cancel.id, 10) is False

        # Daily snapshots
        storage.save_daily_snapshot(10, "2026-12-20", equity=10_000_000, cash=10_000_000, market_value=0)
        storage.save_daily_snapshot(10, "2026-12-21", equity=10_140_000, cash=10_140_000, market_value=0)
        prev = storage.get_previous_snapshot(10, "2026-12-21")
        assert prev is not None and prev.date_str == "2026-12-20"
        assert prev.equity == 10_000_000
    finally:
        storage.close()


def test_is_idx_market_hours() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from src.bot import is_idx_market_hours

    wib = ZoneInfo("Asia/Jakarta")
    # Monday morning session -> open
    assert is_idx_market_hours(datetime(2026, 12, 21, 9, 30, tzinfo=wib)) is True
    # Monday lunch break -> closed
    assert is_idx_market_hours(datetime(2026, 12, 21, 12, 30, tzinfo=wib)) is False
    # Monday afternoon session -> open
    assert is_idx_market_hours(datetime(2026, 12, 21, 15, 0, tzinfo=wib)) is True
    # Monday night -> closed
    assert is_idx_market_hours(datetime(2026, 12, 21, 20, 0, tzinfo=wib)) is False
    # Friday prayer break -> closed
    assert is_idx_market_hours(datetime(2026, 12, 25, 12, 15, tzinfo=wib)) is False
    # Friday afternoon session -> open
    assert is_idx_market_hours(datetime(2026, 12, 25, 14, 15, tzinfo=wib)) is True
    # Saturday -> closed
    assert is_idx_market_hours(datetime(2026, 12, 26, 10, 0, tzinfo=wib)) is False


def test_calculate_lots_from_modal_and_sell_pct() -> None:
    from src.storage import calculate_lots_from_modal, calculate_sell_lots_from_pct

    # Rp 500.000 @ Rp 1.000 -> cost per lot = 100.150 -> 4 lots (400.600)
    assert calculate_lots_from_modal(500_000, 1000) == 4
    # Exact boundary below 1 lot -> 0
    assert calculate_lots_from_modal(100_000, 1000) == 0
    # Zero/negative guard
    assert calculate_lots_from_modal(0, 1000) == 0
    assert calculate_lots_from_modal(500_000, 0) == 0

    assert calculate_sell_lots_from_pct(10, 50) == 5
    assert calculate_sell_lots_from_pct(10, 100) == 10
    assert calculate_sell_lots_from_pct(3, 25) == 1
    assert calculate_sell_lots_from_pct(0, 50) == 0
