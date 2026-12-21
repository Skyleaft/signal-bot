"""Unit tests for IDX stock analyzer and chart generator."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.analyzer import (
    StockDataError,
    apply_screener_filter,
    calculate_lot_plan,
    compute_indicators,
    display_ticker,
    evaluate_bsjp,
    evaluate_signal,
    filter_tickers_by_price,
    normalize_idx_ticker,
    round_idx_tick,
    run_backtest,
)
from src.chart import generate_analysis_chart
from src.storage import BotStorage


def _make_ohlcv(prices: list[float], volumes: list[float] | None = None) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=len(prices), freq="B")
    close = np.array(prices, dtype=float)
    high = close * 1.015
    low = close * 0.985
    open_p = np.roll(close, 1)
    open_p[0] = close[0]
    vol = np.array(volumes if volumes is not None else [1_000_000] * len(prices), dtype=float)
    return pd.DataFrame(
        {
            "Open": open_p,
            "High": high,
            "Low": low,
            "Close": close,
            "Volume": vol,
        },
        index=dates,
    )


def test_normalize_idx_ticker() -> None:
    assert normalize_idx_ticker("bbca") == "BBCA.JK"
    assert normalize_idx_ticker("BBCA.JK") == "BBCA.JK"
    assert normalize_idx_ticker("$TLKM") == "TLKM.JK"
    assert normalize_idx_ticker("ihsg") == "^JKSE"
    assert normalize_idx_ticker("^JKSE") == "^JKSE"
    assert display_ticker("BBCA.JK") == "BBCA"
    assert display_ticker("^JKSE") == "IHSG"

    with pytest.raises(StockDataError):
        normalize_idx_ticker("   ")


def test_compute_indicators_rejects_short_data() -> None:
    df = _make_ohlcv([1000.0] * 10)
    with pytest.raises(StockDataError):
        compute_indicators(df)


def test_bullish_uptrend_recommends_buy() -> None:
    # Steady pullback then strong breakout with high volume -> BUY / STRONG BUY
    base = [5000.0 - i * 15 for i in range(40)]  # mild dip
    rally = [base[-1] + i * 45 for i in range(1, 31)]  # strong uptrend
    prices = base + rally
    volumes = [1_000_000] * (len(prices) - 1) + [2_500_000]
    df = _make_ohlcv(prices, volumes=volumes)

    result = evaluate_signal(df, symbol="BBCA.JK", info={"shortName": "Bank Central Asia Tbk"})
    assert result.display_symbol == "BBCA"
    assert result.ma_9 is not None
    assert result.ma_26 is not None
    assert result.ma_9 > result.ma_26
    assert "Bullish" in result.ma_cross_status or "Golden Cross" in result.ma_cross_status
    assert result.recommendation in {"BUY", "STRONG BUY"}
    assert result.score >= 2
    assert result.target_price > result.last_price
    assert result.stop_loss < result.last_price

    chart_buf = generate_analysis_chart(result)
    assert chart_buf is not None
    assert chart_buf.getvalue().startswith(b"\x89PNG")


def test_bearish_downtrend_recommends_sell() -> None:
    # Rally then sharp breakdown with high volume -> SELL / STRONG SELL
    rally = [4000.0 + i * 20 for i in range(40)]
    drop = [rally[-1] - i * 55 for i in range(1, 31)]
    prices = rally + drop
    volumes = [1_000_000] * (len(prices) - 1) + [3_000_000]
    df = _make_ohlcv(prices, volumes=volumes)

    result = evaluate_signal(df, symbol="GOTO.JK")
    assert result.recommendation in {"SELL", "STRONG SELL"}
    assert result.score <= -2
    assert result.target_price < result.last_price
    assert result.stop_loss > result.last_price


def test_filter_tickers_by_price() -> None:
    prices = {
        "GOTO.JK": 85.0,
        "BUKA.JK": 125.0,
        "DEWA.JK": 110.0,
        "BUMI.JK": 180.0,
        "BBCA.JK": 9800.0,
    }
    matched = filter_tickers_by_price(prices, min_price=100.0, max_price=200.0)
    assert matched == ["DEWA.JK", "BUKA.JK", "BUMI.JK"]

    with pytest.raises(StockDataError):
        filter_tickers_by_price(prices, min_price=300.0, max_price=100.0)


def test_round_idx_tick() -> None:
    assert round_idx_tick(153.4) == 153.0
    assert round_idx_tick(347.0) == 348.0
    assert round_idx_tick(1243.0) == 1245.0
    assert round_idx_tick(3416.0) == 3420.0
    assert round_idx_tick(9512.0) == 9500.0


def test_calculate_lot_plan_and_backtest() -> None:
    base = [5000.0 - i * 15 for i in range(40)]
    rally = [base[-1] + i * 45 for i in range(1, 41)]
    df = _make_ohlcv(base + rally)
    analysis = evaluate_signal(df, symbol="BBCA.JK")

    assert analysis.mfi_14 is not None
    assert analysis.obv_trend in {"Akumulasi", "Distribusi"}

    plan = calculate_lot_plan(analysis, modal=50_000_000, risk_pct=2.0)
    assert plan.max_lots >= 0
    assert plan.total_shares == plan.max_lots * 100
    assert plan.position_value <= 50_000_000

    bt = run_backtest(df, symbol="BBCA.JK", period="1y")
    assert bt.total_bars > 0
    assert 0.0 <= bt.win_rate_pct <= 100.0

    filtered = apply_screener_filter([analysis], "buy_only")
    assert len(filtered) == (1 if "BUY" in analysis.recommendation else 0)


def test_bot_storage_watchlist_and_alerts() -> None:
    storage = BotStorage(":memory:")
    try:
        assert storage.add_watchlist(123, "BBCA.JK") is True
        assert storage.add_watchlist(123, "BBCA.JK") is False
        assert storage.get_watchlist(123) == ["BBCA.JK"]
        assert storage.remove_watchlist(123, "BBCA.JK") is True
        assert storage.get_watchlist(123) == []

        alert_id = storage.add_alert(123, 456, "TLKM.JK", 3500.0, "above")
        assert len(storage.get_user_alerts(123)) == 1
        storage.mark_alert_triggered(alert_id)
        assert storage.get_user_alerts(123) == []

        storage.set_daily_channel(999, 888)
        assert storage.get_daily_channels() == [888]
        storage.set_daily_channel(999, None)
        assert storage.get_daily_channels() == []
    finally:
        storage.close()


def test_evaluate_bsjp_strong_candidate() -> None:
    # Mild consolidation followed by healthy green breakout closing near High with volume spike
    base = [1000.0 - i * 2 for i in range(25)]
    rally = [base[-1] + i * 5 for i in range(1, 20)]
    prices = base + rally + [rally[-1] * 1.035]  # +3.5% healthy gain
    volumes = [1_000_000] * (len(prices) - 1) + [2_200_000]
    df = _make_ohlcv(prices, volumes=volumes)
    # Force strong close near daily High on the last bar
    last_idx = df.index[-1]
    last_close = float(df.loc[last_idx, "Close"])
    df.loc[last_idx, "Low"] = last_close * 0.97
    df.loc[last_idx, "High"] = last_close * 1.003

    cand = evaluate_bsjp(df, symbol="BRIS.JK")
    assert cand.display_symbol == "BRIS"
    assert cand.bsjp_score >= 7
    assert cand.status == "LAYAK BSJP"
    assert cand.close_position_pct >= 80.0
    assert cand.volume_ratio >= 1.5
    assert cand.tp_price > cand.entry_price > cand.sl_price
    assert cand.tp_price == round_idx_tick(cand.tp_price)
    assert cand.sl_price == round_idx_tick(cand.sl_price)


def test_evaluate_bsjp_weak_candidate_avoid() -> None:
    # Downtrend ending with red candle and low close near Low
    prices = [2000.0 - i * 15 for i in range(45)]
    df = _make_ohlcv(prices, volumes=[500_000] * len(prices))
    last_idx = df.index[-1]
    last_close = float(df.loc[last_idx, "Close"])
    df.loc[last_idx, "Low"] = last_close * 0.995
    df.loc[last_idx, "High"] = last_close * 1.05

    cand = evaluate_bsjp(df, symbol="GOTO.JK")
    assert cand.bsjp_score < 5
    assert cand.status == "HINDARI"
