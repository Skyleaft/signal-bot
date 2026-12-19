"""Unit tests for IDX stock analyzer and chart generator."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.analyzer import (
    StockDataError,
    compute_indicators,
    display_ticker,
    evaluate_signal,
    filter_tickers_by_price,
    normalize_idx_ticker,
)
from src.chart import generate_analysis_chart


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
