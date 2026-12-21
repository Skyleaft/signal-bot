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
    mfi_14: float | None
    obv_trend: str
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


def round_idx_tick(price: float) -> float:
    """Round price to the nearest official IDX (BEI) tick size."""
    if price <= 0:
        return 1.0
    if price < 200:
        tick = 1.0
    elif price < 500:
        tick = 2.0
    elif price < 2000:
        tick = 5.0
    elif price < 5000:
        tick = 10.0
    else:
        tick = 25.0
    return max(tick, round(price / tick) * tick)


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

    # Volume average & OBV (On-Balance Volume)
    data["VOL_SMA_20"] = volume.rolling(window=20, min_periods=5).mean()
    direction = np.sign(close.diff()).fillna(0.0)
    data["OBV"] = (direction * volume).cumsum()
    data["OBV_SMA_20"] = data["OBV"].rolling(window=20, min_periods=5).mean()

    # MFI (14) - Money Flow Index
    typical_price = (high + low + close) / 3.0
    raw_money_flow = typical_price * volume
    tp_diff = typical_price.diff()
    pos_flow = raw_money_flow.where(tp_diff > 0, 0.0)
    neg_flow = raw_money_flow.where(tp_diff < 0, 0.0)
    pos_sum = pos_flow.rolling(window=14, min_periods=14).sum()
    neg_sum = neg_flow.rolling(window=14, min_periods=14).sum()
    mfi_ratio = pos_sum / neg_sum.replace(0.0, np.nan)
    mfi = 100.0 - (100.0 / (1.0 + mfi_ratio))
    mfi = mfi.where(neg_sum != 0.0, 100.0)
    mfi = mfi.where(~((pos_sum == 0.0) & (neg_sum == 0.0)), 50.0)
    data["MFI_14"] = mfi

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
    mfi_14 = _safe_float(latest.get("MFI_14"))
    obv = _safe_float(latest.get("OBV"))
    obv_sma_20 = _safe_float(latest.get("OBV_SMA_20"))

    volume = int(latest.get("Volume", 0) or 0)
    avg_vol_20 = _safe_float(latest.get("VOL_SMA_20")) or float(volume)

    recent_20 = data.tail(20)
    support_20 = float(recent_20["Low"].min())
    resistance_20 = float(recent_20["High"].max())

    score = 0
    max_score = 10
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

    # 5. Volume, OBV & MFI Confirmation
    obv_trend = "-"
    if obv is not None and obv_sma_20 is not None:
        if obv > obv_sma_20:
            obv_trend = "Akumulasi"
            if change > 0:
                score += 1
                reasons.append("OBV di atas rata-rata (indikasi akumulasi).")
        else:
            obv_trend = "Distribusi"
            if change < 0:
                score -= 1
                reasons.append("OBV di bawah rata-rata (indikasi distribusi).")

    if mfi_14 is not None:
        if mfi_14 < 25:
            score += 1
            reasons.append(f"MFI rendah ({mfi_14:.1f}), tekanan jual mulai jenuh.")
        elif mfi_14 > 80:
            score -= 1
            reasons.append(f"MFI jenuh beli ({mfi_14:.1f}), waspadai koreksi.")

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
    if symbol.endswith(".JK"):
        stop_loss = round_idx_tick(stop_loss)
        target_price = round_idx_tick(target_price)
        support_20 = round_idx_tick(support_20)
        resistance_20 = round_idx_tick(resistance_20)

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
        mfi_14=mfi_14,
        obv_trend=obv_trend,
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


def fetch_latest_prices(symbols: list[str]) -> dict[str, float]:
    """Batch-fetch latest closing prices for a list of Yahoo Finance symbols."""
    if not symbols:
        return {}
    try:
        batch_df = yf.download(
            tickers=symbols,
            period="5d",
            interval="1d",
            group_by="ticker",
            threads=True,
            progress=False,
        )
    except Exception as exc:
        logger.exception("Gagal mengambil data batch harga")
        raise StockDataError(f"Gagal memindai harga saham BEI: {exc}") from exc

    if batch_df is None or batch_df.empty:
        return {}

    latest_prices: dict[str, float] = {}
    is_multi = isinstance(batch_df.columns, pd.MultiIndex)
    for symbol in symbols:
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
    return latest_prices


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


def apply_screener_filter(
    results: list[StockAnalysis],
    filter_mode: str = "semua",
) -> list[StockAnalysis]:
    """Filter analyzed stocks by signal, RSI, or volume criteria."""
    if filter_mode == "buy_only":
        return [r for r in results if "BUY" in r.recommendation]
    if filter_mode == "sell_only":
        return [r for r in results if "SELL" in r.recommendation]
    if filter_mode == "oversold":
        return [r for r in results if r.rsi_14 is not None and r.rsi_14 < 35]
    if filter_mode == "volume_tinggi":
        return [r for r in results if r.avg_volume_20 > 0 and (r.volume / r.avg_volume_20) >= 1.5]
    return results


def find_stocks_in_price_range(
    min_price: float,
    max_price: float,
    period: str = "6mo",
    limit: int = 10,
    filter_mode: str = "semua",
) -> tuple[list[StockAnalysis], int]:
    """Find IDX stocks within [min_price, max_price] and analyze them.

    Returns (analyzed_results_sorted_by_score, total_matched_count).
    """
    if min_price < 0 or max_price <= 0:
        raise StockDataError("Rentang harga harus bernilai positif.")
    if min_price > max_price:
        raise StockDataError("Harga minimum tidak boleh lebih besar dari harga maksimum.")

    candidates = [f"{code}.JK" for code in IDX_STOCK_UNIVERSE if code != "IHSG"]
    latest_prices = fetch_latest_prices(candidates)
    if not latest_prices:
        raise StockDataError("Data pasar BEI sementara tidak tersedia.")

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

    results = apply_screener_filter(results, filter_mode)
    results.sort(key=lambda item: (item.score, item.confidence_pct), reverse=True)
    return results, total_matched


@dataclass(frozen=True)
class LotPlan:
    """Position sizing result in IDX lots (1 lot = 100 shares)."""

    symbol: str
    display_symbol: str
    entry_price: float
    stop_loss: float
    target_price: float
    modal: float
    risk_pct: float
    max_risk_rp: float
    risk_per_share: float
    max_lots: int
    total_shares: int
    position_value: float
    potential_profit: float
    risk_reward_ratio: float


def calculate_lot_plan(
    analysis: StockAnalysis,
    modal: float,
    risk_pct: float = 2.0,
    entry_override: float | None = None,
) -> LotPlan:
    """Calculate optimal IDX lot size based on capital, risk %, and Stop Loss."""
    if modal <= 0:
        raise StockDataError("Modal harus lebih besar dari 0.")
    if risk_pct <= 0 or risk_pct > 100:
        raise StockDataError("Persentase risiko harus antara 0% dan 100%.")

    entry = float(entry_override) if entry_override and entry_override > 0 else analysis.last_price
    if analysis.symbol.endswith(".JK"):
        entry = round_idx_tick(entry)

    sl = analysis.stop_loss if analysis.stop_loss < entry else round_idx_tick(entry * 0.95)
    tp = analysis.target_price if analysis.target_price > entry else round_idx_tick(entry * 1.10)

    risk_per_share = max(1.0, entry - sl)
    max_risk_rp = modal * (risk_pct / 100.0)

    # Cap by both risk budget and available capital
    shares_by_risk = int(max_risk_rp // risk_per_share)
    shares_by_capital = int(modal // entry)
    max_shares = min(shares_by_risk, shares_by_capital)
    max_lots = max(0, max_shares // 100)
    total_shares = max_lots * 100

    position_value = total_shares * entry
    potential_profit = total_shares * max(0.0, tp - entry)
    reward_per_share = max(0.0, tp - entry)
    rr_ratio = reward_per_share / risk_per_share if risk_per_share > 0 else 0.0

    return LotPlan(
        symbol=analysis.symbol,
        display_symbol=analysis.display_symbol,
        entry_price=entry,
        stop_loss=sl,
        target_price=tp,
        modal=modal,
        risk_pct=risk_pct,
        max_risk_rp=max_risk_rp,
        risk_per_share=risk_per_share,
        max_lots=max_lots,
        total_shares=total_shares,
        position_value=position_value,
        potential_profit=potential_profit,
        risk_reward_ratio=rr_ratio,
    )


@dataclass(frozen=True)
class BacktestResult:
    """Historical backtest summary for MA Cross 9/26 + RSI strategy."""

    symbol: str
    display_symbol: str
    period: str
    total_bars: int
    total_trades: int
    winning_trades: int
    win_rate_pct: float
    strategy_return_pct: float
    buy_hold_return_pct: float
    max_drawdown_pct: float


def run_backtest(df: pd.DataFrame, symbol: str, period: str = "2y") -> BacktestResult:
    """Backtest MA Cross 9/26 + RSI strategy on historical OHLCV DataFrame."""
    data = compute_indicators(df).dropna(subset=["MA_9", "MA_26", "RSI_14"]).copy()
    if len(data) < 10:
        raise StockDataError("Data historis tidak mencukupi untuk backtest.")

    capital = 1.0
    peak = 1.0
    max_dd = 0.0
    in_position = False
    entry_price = 0.0
    trades: list[float] = []

    closes = data["Close"].astype(float).tolist()
    ma9s = data["MA_9"].astype(float).tolist()
    ma26s = data["MA_26"].astype(float).tolist()
    rsis = data["RSI_14"].astype(float).tolist()

    for i in range(1, len(closes)):
        price = closes[i]
        prev_price = closes[i - 1]
        ma9, ma26, rsi = ma9s[i], ma26s[i], rsis[i]

        if in_position and prev_price > 0:
            capital *= price / prev_price
            peak = max(peak, capital)
            dd = (peak - capital) / peak * 100.0
            max_dd = max(max_dd, dd)

        if not in_position and ma9 > ma26 and rsi < 70:
            in_position = True
            entry_price = price
        elif in_position and (ma9 < ma26 or rsi > 80):
            in_position = False
            if entry_price > 0:
                trades.append((price - entry_price) / entry_price * 100.0)
            entry_price = 0.0

    if in_position and entry_price > 0:
        trades.append((closes[-1] - entry_price) / entry_price * 100.0)

    total_trades = len(trades)
    winning_trades = sum(1 for t in trades if t > 0)
    win_rate = (winning_trades / total_trades * 100.0) if total_trades > 0 else 0.0
    strategy_ret = (capital - 1.0) * 100.0
    buy_hold_ret = ((closes[-1] / closes[0]) - 1.0) * 100.0 if closes[0] > 0 else 0.0

    return BacktestResult(
        symbol=symbol,
        display_symbol=display_ticker(symbol),
        period=period,
        total_bars=len(data),
        total_trades=total_trades,
        winning_trades=winning_trades,
        win_rate_pct=win_rate,
        strategy_return_pct=strategy_ret,
        buy_hold_return_pct=buy_hold_ret,
        max_drawdown_pct=max_dd,
    )


def backtest_stock(raw_ticker: str, period: str = "2y") -> BacktestResult:
    """Fetch historical IDX data and run MA Cross 9/26 + RSI backtest."""
    symbol = normalize_idx_ticker(raw_ticker)
    try:
        df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=True)
    except Exception as exc:
        logger.exception("Gagal mengambil data backtest untuk %s", symbol)
        raise StockDataError(f"Gagal mengambil data backtest untuk `{symbol}`: {exc}") from exc

    if df is None or df.empty:
        raise StockDataError(f"Data historis untuk `{symbol}` tidak ditemukan.")

    return run_backtest(df=df, symbol=symbol, period=period)


@dataclass
class BSJPCandidate:
    """Screening result for BSJP (Beli Sore Jual Pagi) overnight momentum strategy."""

    symbol: str
    display_symbol: str
    company_name: str
    last_price: float
    prev_close: float
    change_pct: float
    volume: int
    avg_volume_20: float
    volume_ratio: float
    close_position_pct: float
    rsi_14: float | None
    mfi_14: float | None
    obv_trend: str
    ma_cross_status: str
    entry_price: float
    tp_price: float
    tp_pct: float
    sl_price: float
    sl_pct: float
    risk_reward: float
    bsjp_score: int
    max_bsjp_score: int
    status: str  # "LAYAK BSJP", "PANTAU", "HINDARI"
    signals: list[str] = field(default_factory=list)
    analysis: StockAnalysis | None = None


def evaluate_bsjp(
    df: pd.DataFrame,
    symbol: str,
    info: dict[str, Any] | None = None,
) -> BSJPCandidate:
    """Evaluate a stock OHLCV DataFrame for BSJP (Beli Sore Jual Pagi) suitability."""
    analysis = evaluate_signal(df=df, symbol=symbol, info=info)
    data = analysis.history
    assert data is not None and not data.empty

    latest = data.iloc[-1]
    prev = data.iloc[-2] if len(data) >= 2 else latest

    high = float(latest["High"])
    low = float(latest["Low"])
    close = float(latest["Close"])
    prev_close = float(prev["Close"])
    change_pct = analysis.change_pct

    # Position of close inside daily candle range (100% = closed at High)
    candle_range = high - low
    if candle_range > 0:
        close_pos = max(0.0, min(1.0, (close - low) / candle_range))
    else:
        close_pos = 1.0 if close >= prev_close else 0.0
    close_pos_pct = close_pos * 100.0

    vol_ratio = (analysis.volume / analysis.avg_volume_20) if analysis.avg_volume_20 > 0 else 0.0

    score = 0
    max_score = 10
    signals: list[str] = []

    # 1. Daily gain in healthy momentum zone (green candle, not too flat, not overextended near ARA)
    if 1.0 <= change_pct <= 7.0:
        score += 2
        signals.append(f"Penguatan sehat ({change_pct:+.2f}%).")
    elif 0.3 <= change_pct < 1.0:
        score += 1
        signals.append(f"Ditutup hijau tipis ({change_pct:+.2f}%).")
    elif 7.0 < change_pct <= 12.0:
        score += 1
        signals.append(f"Kenaikan agresif ({change_pct:+.2f}%), waspadai profit taking pagi.")
    elif change_pct > 12.0:
        signals.append(f"Lonjakan tinggi ({change_pct:+.2f}%), rawan guyur/profit taking pagi.")
    else:
        signals.append(f"Candle belum menguat ({change_pct:+.2f}%).")

    # 2. Close near High (strong buyer conviction into market close)
    if close_pos >= 0.80:
        score += 2
        signals.append(f"Close kuat dekat High ({close_pos_pct:.0f}% range).")
    elif close_pos >= 0.65:
        score += 1
        signals.append(f"Close cukup kuat ({close_pos_pct:.0f}% range).")
    else:
        signals.append(f"Upper shadow panjang (close {close_pos_pct:.0f}% range).")

    # 3. Volume confirmation (spike vs 20-day average)
    if vol_ratio >= 1.5:
        score += 2
        signals.append(f"Lonjakan volume kuat ({vol_ratio:.1f}x rata-rata 20H).")
    elif vol_ratio >= 1.15:
        score += 1
        signals.append(f"Volume di atas rata-rata ({vol_ratio:.1f}x).")
    else:
        signals.append(f"Volume relatif sepi ({vol_ratio:.1f}x).")

    # 4. Short-term trend & MA alignment
    if analysis.ma_9 is not None and close > analysis.ma_9:
        if analysis.ma_26 is not None and analysis.ma_9 > analysis.ma_26:
            score += 2
            signals.append("Tren pendek bullish (Harga > MA9 > MA26).")
        else:
            score += 1
            signals.append("Harga berada di atas MA9.")
    else:
        signals.append("Harga masih di bawah MA9.")

    # 5. Momentum & Accumulation (RSI, MACD, OBV)
    rsi = analysis.rsi_14
    macd_hist = analysis.macd_hist
    prev_macd_hist = _safe_float(prev.get("MACD_HIST"))
    macd_improving = (
        macd_hist is not None
        and (macd_hist > 0 or (prev_macd_hist is not None and macd_hist > prev_macd_hist))
    )
    rsi_healthy = rsi is not None and 45.0 <= rsi <= 72.0

    if rsi_healthy and macd_improving:
        score += 1
        signals.append(f"Momentum mendukung (RSI {rsi:.1f}, MACD membaik).")
    elif rsi is not None and rsi > 78.0:
        signals.append(f"RSI jenuh beli ({rsi:.1f}), risiko koreksi pagi.")

    if analysis.obv_trend == "Akumulasi":
        score += 1
        signals.append("OBV menunjukkan akumulasi.")

    # Determine BSJP status
    if score >= 7 and change_pct > 0 and close_pos >= 0.65:
        status = "LAYAK BSJP"
    elif score >= 5 and change_pct > 0:
        status = "PANTAU"
    else:
        status = "HINDARI"

    # Tight overnight TP / SL levels rounded to IDX tick size
    atr = analysis.atr_14 or (close * 0.025)
    entry_price = round_idx_tick(close) if symbol.endswith(".JK") else close

    raw_tp = max(entry_price * 1.03, entry_price + 0.8 * atr)
    raw_tp = min(raw_tp, entry_price * 1.06)
    raw_sl = max(entry_price * 0.96, min(entry_price * 0.985, entry_price - 0.8 * atr))

    if symbol.endswith(".JK"):
        tp_price = round_idx_tick(raw_tp)
        sl_price = round_idx_tick(raw_sl)
        if tp_price <= entry_price:
            tp_price = round_idx_tick(entry_price * 1.03)
        if sl_price >= entry_price:
            sl_price = round_idx_tick(entry_price * 0.97)
    else:
        tp_price = raw_tp
        sl_price = raw_sl

    tp_pct = ((tp_price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0
    sl_pct = ((sl_price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0
    risk_per_share = max(0.01, entry_price - sl_price)
    reward_per_share = max(0.0, tp_price - entry_price)
    rr_ratio = reward_per_share / risk_per_share

    code = display_ticker(symbol)
    company_name = (
        (info or {}).get("longName")
        or (info or {}).get("shortName")
        or IDX_STOCK_UNIVERSE.get(code)
        or code
    )
    analysis.company_name = str(company_name)

    return BSJPCandidate(
        symbol=symbol,
        display_symbol=code,
        company_name=str(company_name),
        last_price=close,
        prev_close=prev_close,
        change_pct=change_pct,
        volume=analysis.volume,
        avg_volume_20=analysis.avg_volume_20,
        volume_ratio=vol_ratio,
        close_position_pct=close_pos_pct,
        rsi_14=analysis.rsi_14,
        mfi_14=analysis.mfi_14,
        obv_trend=analysis.obv_trend,
        ma_cross_status=analysis.ma_cross_status,
        entry_price=entry_price,
        tp_price=tp_price,
        tp_pct=tp_pct,
        sl_price=sl_price,
        sl_pct=sl_pct,
        risk_reward=rr_ratio,
        bsjp_score=score,
        max_bsjp_score=max_score,
        status=status,
        signals=signals,
        analysis=analysis,
    )


def screen_bsjp(
    symbols: list[str] | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_score: int = 5,
    limit: int = 10,
    period: str = "3mo",
) -> tuple[list[BSJPCandidate], int]:
    """Batch-screen IDX stocks for BSJP (Beli Sore Jual Pagi) candidates.

    Returns (top_candidates, total_scanned).
    """
    if min_price is not None and max_price is not None and min_price > max_price:
        raise StockDataError("Harga minimum tidak boleh lebih besar dari harga maksimum.")

    target_symbols = (
        [normalize_idx_ticker(s) for s in symbols]
        if symbols
        else [f"{code}.JK" for code in IDX_STOCK_UNIVERSE if code != "IHSG"]
    )
    if not target_symbols:
        return [], 0

    try:
        batch_df = yf.download(
            tickers=target_symbols,
            period=period,
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            threads=True,
            progress=False,
        )
    except Exception as exc:
        logger.exception("Gagal mengambil data batch untuk screener BSJP")
        raise StockDataError(f"Gagal memindai saham BSJP: {exc}") from exc

    if batch_df is None or batch_df.empty:
        raise StockDataError("Data pasar BEI sementara tidak tersedia.")

    is_multi = isinstance(batch_df.columns, pd.MultiIndex)
    scanned = 0
    candidates: list[BSJPCandidate] = []

    for sym in target_symbols:
        try:
            if is_multi:
                if sym not in batch_df.columns.get_level_values(0):
                    continue
                stock_df = batch_df[sym].dropna(subset=["Close", "High", "Low"])
            else:
                stock_df = batch_df.dropna(subset=["Close", "High", "Low"])

            if stock_df is None or len(stock_df) < 20:
                continue

            last_close = _safe_float(stock_df["Close"].iloc[-1])
            if last_close is None or last_close <= 0:
                continue
            if min_price is not None and last_close < min_price:
                continue
            if max_price is not None and last_close > max_price:
                continue

            scanned += 1
            cand = evaluate_bsjp(df=stock_df, symbol=sym)
            if cand.bsjp_score >= min_score and cand.change_pct > 0:
                candidates.append(cand)
        except Exception:
            logger.debug("Melewati %s pada screener BSJP karena data tidak mencukupi.", sym)
            continue

    candidates.sort(
        key=lambda c: (c.bsjp_score, c.close_position_pct, c.volume_ratio),
        reverse=True,
    )
    return candidates[:limit], scanned
