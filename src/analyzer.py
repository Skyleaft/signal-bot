"""IDX (BEI) stock data fetcher, technical indicator calculator, and signal engine."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

from src.config import IDX_STOCK_UNIVERSE, IHSG_INDEX

logger = logging.getLogger(__name__)


class StockDataError(Exception):
    """Raised when stock data cannot be fetched or is insufficient."""


@dataclass
class StockAnalysis:
    """Structured result of technical and fundamental stock analysis."""

    symbol: str
    display_symbol: str
    company_name: str
    sector: str
    currency: str
    last_price: float
    prev_close: float
    change: float
    change_pct: float
    volume: int
    avg_volume_20: float
    rsi_14: float | None
    macd: float | None
    macd_signal: float | None
    macd_hist: float | None
    ma_9: float | None
    ma_26: float | None
    ma_cross_status: str
    sma_200: float | None
    bb_upper: float | None
    bb_lower: float | None
    atr_14: float | None
    support_20: float
    resistance_20: float
    target_price: float
    stop_loss: float
    recommendation: str
    score: int
    max_score: int
    confidence_pct: int
    reasons: list[str] = field(default_factory=list)
    pe_ratio: float | None = None
    pb_ratio: float | None = None
    market_cap: float | None = None
    dividend_yield: float | None = None
    week_52_high: float | None = None
    week_52_low: float | None = None
    history: pd.DataFrame | None = None


def normalize_idx_ticker(raw: str) -> str:
    """Normalize user input ticker into Yahoo Finance IDX format."""
    cleaned = raw.strip().upper().lstrip("$")
    if not cleaned:
        raise StockDataError("Kode saham tidak boleh kosong.")
    if cleaned in {"IHSG", "JKSE", "^JKSE", "COMPOSITE"}:
        return IHSG_INDEX
    if cleaned.startswith("^") or "." in cleaned:
        return cleaned
    return f"{cleaned}.JK"


def display_ticker(symbol: str) -> str:
    """Format Yahoo Finance ticker for user-friendly display."""
    if symbol == IHSG_INDEX:
        return "IHSG"
    return symbol.removesuffix(".JK")


def _safe_float(val: Any) -> float | None:
    """Convert scalar/pandas value to Python float, returning None if NaN/invalid."""
    if val is None:
        return None
    try:
        fval = float(val)
        return None if np.isnan(fval) or np.isinf(fval) else fval
    except (TypeError, ValueError):
        return None


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute technical indicators on an OHLCV DataFrame."""
    if df is None or df.empty:
        raise StockDataError("Data historis kosong.")

    data = df.copy()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)

    required_cols = {"Open", "High", "Low", "Close", "Volume"}
    missing = required_cols - set(data.columns)
    if missing:
        raise StockDataError(f"Kolom data tidak lengkap: {', '.join(sorted(missing))}")

    data = data.dropna(subset=["Close", "High", "Low"]).copy()
    if len(data) < 20:
        raise StockDataError("Data historis terlalu sedikit (minimal 20 hari perdagangan).")

    close = data["Close"].astype(float)
    high = data["High"].astype(float)
    low = data["Low"].astype(float)
    volume = data["Volume"].astype(float)

    # Moving Averages (MA Cross 9 & 26 + SMA 200)
    data["MA_9"] = close.rolling(window=9, min_periods=9).mean()
    data["MA_26"] = close.rolling(window=26, min_periods=26).mean()
    data["SMA_200"] = close.rolling(window=200, min_periods=200).mean()

    # MACD (12, 26, 9)
    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    data["MACD"] = ema_12 - ema_26
    data["MACD_SIGNAL"] = data["MACD"].ewm(span=9, adjust=False).mean()
    data["MACD_HIST"] = data["MACD"] - data["MACD_SIGNAL"]

    # RSI (14) with Wilder's smoothing
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    # Handle edge case where avg_loss == 0 (pure uptrend) -> RSI 100
    rsi = rsi.where(avg_loss != 0.0, 100.0)
    rsi = rsi.where(~((avg_gain == 0.0) & (avg_loss == 0.0)), 50.0)
    data["RSI_14"] = rsi

    # Bollinger Bands (20, 2)
    bb_mid = close.rolling(window=20, min_periods=20).mean()
    bb_std = close.rolling(window=20, min_periods=20).std()
    data["BB_UPPER"] = bb_mid + (2.0 * bb_std)
    data["BB_LOWER"] = bb_mid - (2.0 * bb_std)

    # ATR (14)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    data["ATR_14"] = tr.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()

    # Volume average
    data["VOL_SMA_20"] = volume.rolling(window=20, min_periods=5).mean()

    return data


def evaluate_signal(
    df: pd.DataFrame,
    symbol: str,
    info: dict[str, Any] | None = None,
) -> StockAnalysis:
    """Evaluate technical indicators and produce BUY / SELL / HOLD recommendation."""
    data = compute_indicators(df)
    info = info or {}

    latest = data.iloc[-1]
    prev = data.iloc[-2] if len(data) >= 2 else latest

    last_price = float(latest["Close"])
    prev_close = float(prev["Close"])
    change = last_price - prev_close
    change_pct = (change / prev_close * 100.0) if prev_close else 0.0

    rsi_14 = _safe_float(latest.get("RSI_14"))
    macd = _safe_float(latest.get("MACD"))
    macd_signal = _safe_float(latest.get("MACD_SIGNAL"))
    macd_hist = _safe_float(latest.get("MACD_HIST"))
    prev_macd = _safe_float(prev.get("MACD"))
    prev_macd_signal = _safe_float(prev.get("MACD_SIGNAL"))

    ma_9 = _safe_float(latest.get("MA_9"))
    ma_26 = _safe_float(latest.get("MA_26"))
    prev_ma_9 = _safe_float(prev.get("MA_9"))
    prev_ma_26 = _safe_float(prev.get("MA_26"))
    sma_200 = _safe_float(latest.get("SMA_200"))
    bb_upper = _safe_float(latest.get("BB_UPPER"))
    bb_lower = _safe_float(latest.get("BB_LOWER"))
    atr_14 = _safe_float(latest.get("ATR_14")) or (last_price * 0.02)

    volume = int(latest.get("Volume", 0) or 0)
    avg_vol_20 = _safe_float(latest.get("VOL_SMA_20")) or float(volume)

    recent_20 = data.tail(20)
    support_20 = float(recent_20["Low"].min())
    resistance_20 = float(recent_20["High"].max())

    score = 0
    max_score = 8
    reasons: list[str] = []

    # 1. Trend Analysis (MA Cross 9 & 26)
    ma_cross_status = "-"
    if ma_9 is not None and ma_26 is not None:
        ma_crossed_up = (
            prev_ma_9 is not None
            and prev_ma_26 is not None
            and prev_ma_9 <= prev_ma_26
            and ma_9 > ma_26
        )
        ma_crossed_down = (
            prev_ma_9 is not None
            and prev_ma_26 is not None
            and prev_ma_9 >= prev_ma_26
            and ma_9 < ma_26
        )
        if ma_crossed_up:
            score += 2
            ma_cross_status = "Golden Cross"
            reasons.append("MA Cross 9/26 Golden Cross (MA9 memotong ke atas MA26).")
        elif ma_crossed_down:
            score -= 2
            ma_cross_status = "Death Cross"
            reasons.append("MA Cross 9/26 Death Cross (MA9 memotong ke bawah MA26).")
        elif last_price > ma_9 > ma_26:
            score += 2
            ma_cross_status = "Bullish (MA9 > MA26)"
            reasons.append("Bullish trend: Harga di atas MA9 & MA26.")
        elif last_price < ma_9 < ma_26:
            score -= 2
            ma_cross_status = "Bearish (MA9 < MA26)"
            reasons.append("Bearish trend: Harga di bawah MA9 & MA26.")
        elif ma_9 > ma_26:
            score += 1
            ma_cross_status = "Bullish (MA9 > MA26)"
            reasons.append("MA9 berada di atas MA26 (momentum tren naik).")
        else:
            score -= 1
            ma_cross_status = "Bearish (MA9 < MA26)"
            reasons.append("MA9 berada di bawah MA26 (momentum tren turun).")
    elif ma_9 is not None:
        if last_price > ma_9:
            score += 1
            reasons.append("Harga berada di atas MA9.")
        else:
            score -= 1
            reasons.append("Harga berada di bawah MA9.")

    if sma_200 is not None:
        if last_price > sma_200:
            score += 1
            reasons.append("Tren jangka panjang kuat (di atas SMA200).")
        else:
            score -= 1
            reasons.append("Tren jangka panjang lemah (di bawah SMA200).")

    # 2. Momentum (RSI 14)
    if rsi_14 is not None:
        if rsi_14 < 30:
            score += 2
            reasons.append(f"RSI oversold ({rsi_14:.1f}), berpotensi technical rebound.")
        elif rsi_14 <= 45:
            score += 1
            reasons.append(f"RSI di area akumulasi ({rsi_14:.1f}).")
        elif rsi_14 > 70:
            score -= 2
            reasons.append(f"RSI overbought ({rsi_14:.1f}), rawan profit taking.")
        else:
            reasons.append(f"RSI netral ({rsi_14:.1f}).")

    # 3. MACD Crossover & Histogram
    if macd is not None and macd_signal is not None:
        crossed_up = (
            prev_macd is not None
            and prev_macd_signal is not None
            and prev_macd <= prev_macd_signal
            and macd > macd_signal
        )
        crossed_down = (
            prev_macd is not None
            and prev_macd_signal is not None
            and prev_macd >= prev_macd_signal
            and macd < macd_signal
        )
        if crossed_up:
            score += 2
            reasons.append("MACD Golden Cross (sinyal momentum naik baru).")
        elif crossed_down:
            score -= 2
            reasons.append("MACD Death Cross (sinyal momentum turun baru).")
        elif macd > macd_signal:
            score += 1
            reasons.append("MACD berada di atas garis Signal (momentum positif).")
        else:
            score -= 1
            reasons.append("MACD berada di bawah garis Signal (momentum negatif).")

    # 4. Bollinger Bands
    if bb_lower is not None and bb_upper is not None:
        if last_price <= bb_lower * 1.01:
            score += 1
            reasons.append("Harga mendekati Lower Bollinger Band (area support).")
        elif last_price >= bb_upper * 0.99:
            score -= 1
            reasons.append("Harga mendekati Upper Bollinger Band (area resistance).")

    # 5. Volume Confirmation
    if avg_vol_20 > 0 and volume > 0:
        vol_ratio = volume / avg_vol_20
        if vol_ratio >= 1.5 and change > 0:
            score += 1
            reasons.append(f"Volume tinggi ({vol_ratio:.1f}x rata-rata) mengonfirmasi kenaikan.")
        elif vol_ratio >= 1.5 and change < 0:
            score -= 1
            reasons.append(f"Volume tinggi ({vol_ratio:.1f}x rata-rata) disertai tekanan jual.")

    # Determine Recommendation
    if score >= 4:
        recommendation = "STRONG BUY"
    elif score >= 2:
        recommendation = "BUY"
    elif score <= -4:
        recommendation = "STRONG SELL"
    elif score <= -2:
        recommendation = "SELL"
    else:
        recommendation = "HOLD"

    # Risk Management Levels (TP & SL)
    if "BUY" in recommendation:
        stop_loss = max(support_20 * 0.98, last_price - (1.5 * atr_14))
        target_price = max(resistance_20, last_price + (2.5 * atr_14))
    elif "SELL" in recommendation:
        stop_loss = min(resistance_20 * 1.02, last_price + (1.5 * atr_14))
        target_price = min(support_20, last_price - (2.0 * atr_14))
    else:
        stop_loss = support_20
        target_price = resistance_20

    stop_loss = max(1.0, stop_loss)
    target_price = max(1.0, target_price)

    confidence_pct = min(95, max(35, int(50 + (abs(score) / max_score) * 45)))

    company_name = (
        info.get("longName")
        or info.get("shortName")
        or display_ticker(symbol)
    )
    sector = info.get("sector") or ("Indeks Pasar" if symbol == IHSG_INDEX else "-")
    currency = info.get("currency") or "IDR"

    return StockAnalysis(
        symbol=symbol,
        display_symbol=display_ticker(symbol),
        company_name=str(company_name),
        sector=str(sector),
        currency=str(currency),
        last_price=last_price,
        prev_close=prev_close,
        change=change,
        change_pct=change_pct,
        volume=volume,
        avg_volume_20=avg_vol_20,
        rsi_14=rsi_14,
        macd=macd,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        ma_9=ma_9,
        ma_26=ma_26,
        ma_cross_status=ma_cross_status,
        sma_200=sma_200,
        bb_upper=bb_upper,
        bb_lower=bb_lower,
        atr_14=atr_14,
        support_20=support_20,
        resistance_20=resistance_20,
        target_price=target_price,
        stop_loss=stop_loss,
        recommendation=recommendation,
        score=score,
        max_score=max_score,
        confidence_pct=confidence_pct,
        reasons=reasons,
        pe_ratio=_safe_float(info.get("trailingPE")),
        pb_ratio=_safe_float(info.get("priceToBook")),
        market_cap=_safe_float(info.get("marketCap")),
        dividend_yield=_safe_float(info.get("dividendYield")),
        week_52_high=_safe_float(info.get("fiftyTwoWeekHigh")),
        week_52_low=_safe_float(info.get("fiftyTwoWeekLow")),
        history=data,
    )


def analyze_stock(raw_ticker: str, period: str = "6mo") -> StockAnalysis:
    """Fetch IDX stock data from Yahoo Finance and return full analysis."""
    symbol = normalize_idx_ticker(raw_ticker)
    try:
        ticker = yf.Ticker(symbol)
        df = ticker.history(period=period, interval="1d", auto_adjust=True)
    except Exception as exc:
        logger.exception("Gagal mengambil data untuk %s", symbol)
        raise StockDataError(f"Gagal mengambil data untuk `{symbol}`: {exc}") from exc

    if df is None or df.empty:
        raise StockDataError(
            f"Data untuk `{symbol}` tidak ditemukan. Pastikan kode saham BEI benar (contoh: `BBCA`, `BBRI`, `TLKM`)."
        )

    info: dict[str, Any] = {}
    try:
        info = ticker.info or {}
    except Exception:
        logger.warning("Gagal mengambil metadata info untuk %s, lanjut dengan data teknikal.", symbol)

    return evaluate_signal(df=df, symbol=symbol, info=info)


def filter_tickers_by_price(
    latest_prices: dict[str, float],
    min_price: float,
    max_price: float,
) -> list[str]:
    """Filter ticker symbols whose latest price falls within [min_price, max_price]."""
    if min_price < 0 or max_price <= 0:
        raise StockDataError("Rentang harga harus bernilai positif.")
    if min_price > max_price:
        raise StockDataError("Harga minimum tidak boleh lebih besar dari harga maksimum.")

    matched = [
        symbol
        for symbol, price in latest_prices.items()
        if min_price <= price <= max_price
    ]
    matched.sort(key=lambda s: latest_prices[s])
    return matched


def find_stocks_in_price_range(
    min_price: float,
    max_price: float,
    period: str = "6mo",
    limit: int = 10,
) -> tuple[list[StockAnalysis], int]:
    """Find IDX stocks within [min_price, max_price] and analyze them.

    Returns (analyzed_results_sorted_by_score, total_matched_count).
    """
    if min_price < 0 or max_price <= 0:
        raise StockDataError("Rentang harga harus bernilai positif.")
    if min_price > max_price:
        raise StockDataError("Harga minimum tidak boleh lebih besar dari harga maksimum.")

    candidates = [f"{code}.JK" for code in IDX_STOCK_UNIVERSE if code != "IHSG"]
    try:
        batch_df = yf.download(
            tickers=candidates,
            period="5d",
            interval="1d",
            group_by="ticker",
            threads=True,
            progress=False,
        )
    except Exception as exc:
        logger.exception("Gagal mengambil data batch rentang harga")
        raise StockDataError(f"Gagal memindai harga saham BEI: {exc}") from exc

    if batch_df is None or batch_df.empty:
        raise StockDataError("Data pasar BEI sementara tidak tersedia.")

    latest_prices: dict[str, float] = {}
    is_multi = isinstance(batch_df.columns, pd.MultiIndex)
    for symbol in candidates:
        try:
            if is_multi:
                if symbol not in batch_df.columns.get_level_values(0):
                    continue
                close_series = batch_df[symbol]["Close"].dropna()
            else:
                close_series = batch_df["Close"].dropna()
            if not close_series.empty:
                price = _safe_float(close_series.iloc[-1])
                if price is not None and price > 0:
                    latest_prices[symbol] = price
        except Exception:
            continue

    matched_symbols = filter_tickers_by_price(latest_prices, min_price, max_price)
    total_matched = len(matched_symbols)
    if total_matched == 0:
        return [], 0

    results: list[StockAnalysis] = []
    for symbol in matched_symbols[:limit]:
        try:
            analysis = analyze_stock(symbol, period=period)
            results.append(analysis)
        except Exception:
            logger.warning("Gagal menganalisis %s dalam pencarian rentang harga", symbol)

    results.sort(key=lambda item: (item.score, item.confidence_pct), reverse=True)
    return results, total_matched
