"""Beginner-friendly IDX trading helpers: safety check, fee/BEP, avg down, glossary, dividends, and news."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import yfinance as yf

from src.analyzer import (
    StockAnalysis,
    StockDataError,
    display_ticker,
    normalize_idx_ticker,
    round_idx_tick,
)

logger = logging.getLogger(__name__)


# --- Kamus Istilah Saham BEI (Glossary) ---
IDX_GLOSSARY: dict[str, tuple[str, str]] = {
    "ARA": (
        "ARA (Auto Rejection Atas)",
        "Batas maksimum kenaikan harga saham dalam satu hari perdagangan di BEI. "
        "Saham yang sudah dekat ARA rawan profit taking atau koreksi tajam keesokan harinya.",
    ),
    "ARB": (
        "ARB (Auto Rejection Bawah)",
        "Batas maksimum penurunan harga saham dalam satu hari perdagangan di BEI. "
        "Jika terkunci ARB, saham bisa sulit dijual karena antrean jual menumpuk tanpa pembeli.",
    ),
    "LOT": (
        "Lot",
        "Satuan minimum pembelian saham di BEI. **1 lot = 100 lembar saham**. "
        "Contoh: saham harga Rp 1.000 berarti 1 lot = Rp 100.000 (belum termasuk fee broker).",
    ),
    "FRAKSI": (
        "Fraksi Harga (Tick Size)",
        "Kelipatan resmi perubahan harga saham di BEI:\n"
        "• < Rp 200: Rp 1\n• Rp 200–499: Rp 2\n• Rp 500–1.999: Rp 5\n"
        "• Rp 2.000–4.999: Rp 10\n• ≥ Rp 5.000: Rp 25",
    ),
    "BSJP": (
        "BSJP (Beli Sore Jual Pagi)",
        "Strategi trading singkat (overnight): membeli saham yang menguat sehat dengan volume tinggi "
        "menjelang penutupan bursa (15:30–15:50 WIB), lalu menjualnya di pagi hari berikutnya (09:00–09:30 WIB). "
        "Wajib disiplin Stop Loss.",
    ),
    "RSI": (
        "RSI (Relative Strength Index)",
        "Indikator momentum skala 0–100. Umumnya:\n"
        "• **< 30**: *Oversold* (jenuh jual, berpotensi mantul)\n"
        "• **30–70**: Area normal\n"
        "• **> 70**: *Overbought* (jenuh beli, rawan koreksi)",
    ),
    "MFI": (
        "MFI (Money Flow Index)",
        "Mirip RSI tetapi menggabungkan harga **dan volume** (skala 0–100) untuk melihat arus uang masuk/keluar. "
        "< 25 menandakan tekanan jual mulai jenuh; > 80 menandakan jenuh beli.",
    ),
    "OBV": (
        "OBV (On-Balance Volume)",
        "Indikator akumulasi/distribusi berbasis volume. Jika OBV naik di atas rata-rata, "
        "berarti ada indikasi **akumulasi** (minat beli lebih dominan).",
    ),
    "MACD": (
        "MACD (Moving Average Convergence Divergence)",
        "Indikator tren & momentum. Saat garis MACD memotong ke atas garis Signal (*Golden Cross*), "
        "momentum cenderung naik. Sebaliknya (*Death Cross*) menandakan pelemahan.",
    ),
    "MA_CROSS": (
        "MA Cross (9/26)",
        "Perbandingan rata-rata harga 9 hari (pendek) dan 26 hari (menengah). "
        "Jika MA9 memotong ke atas MA26 (*Golden Cross*), sinyal awal tren naik. "
        "Jika MA9 di bawah MA26, tren jangka pendek sedang turun.",
    ),
    "BOLLINGER": (
        "Bollinger Bands",
        "Pita volatilitas di sekitar rata-rata 20 hari. Harga dekat pita bawah sering menjadi area pantulan "
        "(support), sedangkan dekat pita atas rawan tertahan (resistance).",
    ),
    "SUPPORT": (
        "Support",
        "Area harga bawah di mana tekanan beli biasanya muncul sehingga penurunan cenderung tertahan.",
    ),
    "RESISTANCE": (
        "Resistance",
        "Area harga atas di mana tekanan jual biasanya muncul sehingga kenaikan cenderung tertahan.",
    ),
    "CUT_LOSS": (
        "Cut Loss (Stop Loss)",
        "Menjual saham saat harga turun menyentuh batas risiko yang sudah ditentukan sejak awal, "
        "agar kerugian tidak membesar.",
    ),
    "TAKE_PROFIT": (
        "Take Profit (TP)",
        "Target harga jual untuk mengamankan keuntungan sesuai rencana trading.",
    ),
    "TRAILING_STOP": (
        "Trailing Stop",
        "Stop Loss dinamis yang ikut dinaikkan mengikuti kenaikan harga saham untuk mengunci profit "
        "sambil tetap memberi ruang jika tren berlanjut naik.",
    ),
    "AVG_DOWN": (
        "Average Down",
        "Membeli lagi saham yang sedang rugi di harga lebih rendah untuk menurunkan harga rata-rata beli. "
        "Berbahaya jika dilakukan pada saham yang sedang downtrend kuat tanpa alasan fundamental/teknikal jelas.",
    ),
    "BEP": (
        "BEP (Break-Even Point)",
        "Harga jual impas di mana total uang yang diterima sudah menutup modal beli **ditambah fee broker beli & jual**.",
    ),
    "PER": (
        "PER (Price to Earnings Ratio)",
        "Perbandingan harga saham terhadap laba per lembar saham. Semakin rendah PER biasanya semakin murah "
        "secara valuasi (tetap perlu dibandingkan dengan sesama sektornya).",
    ),
    "PBV": (
        "PBV (Price to Book Value)",
        "Perbandingan harga saham terhadap nilai buku per lembar. PBV < 1x berarti diperdagangkan di bawah nilai bukunya, "
        "meski perlu dicek apakah kinerjanya sehat.",
    ),
    "DIVIDEND_TRAP": (
        "Dividend Trap",
        "Kondisi ketika investor membeli saham tepat sebelum *cum date* demi dividen, "
        "tetapi harga saham turun lebih dalam daripada nilai dividennya saat *ex date*.",
    ),
    "CUM_DATE": (
        "Cum Date (Dividend)",
        "Hari terakhir untuk membeli saham agar berhak mendapatkan dividen pada periode tersebut.",
    ),
    "EX_DATE": (
        "Ex Date (Dividend)",
        "Hari pertama saham diperdagangkan tanpa hak dividen. Harga saham sering terkoreksi di tanggal ini.",
    ),
    "RISK_REWARD": (
        "Risk:Reward Ratio (R:R)",
        "Perbandingan antara potensi rugi (jarak Entry ke SL) dengan potensi untung (jarak Entry ke TP). "
        "Pemula disarankan memilih minimal **1 : 1,5** atau **1 : 2**.",
    ),
    "BLUECHIP": (
        "Saham Blue Chip",
        "Saham perusahaan besar, mapan, likuid, dan umumnya berfundamental kuat (contoh: BBCA, BBRI, BMRI, TLKM, ASII). "
        "Lebih ramah bagi pemula dibanding saham gorengan.",
    ),
    "LIKUIDITAS": (
        "Likuiditas",
        "Seberapa mudah saham dibeli atau dijual tanpa mengubah harga terlalu jauh. "
        "Diukur dari volume dan nilai transaksi harian. Hindari saham yang terlalu sepi.",
    ),
}


def lookup_glossary(query: str) -> tuple[str, str, str] | None:
    """Look up a term in the IDX glossary (exact key, alias, or substring match)."""
    q = query.strip().upper().replace(" ", "_").replace("-", "_")
    if not q:
        return None
    if q in IDX_GLOSSARY:
        title, desc = IDX_GLOSSARY[q]
        return q, title, desc

    # Substring match on key or title
    q_plain = query.strip().lower()
    for key, (title, desc) in IDX_GLOSSARY.items():
        if q_plain in key.lower().replace("_", " ") or q_plain in title.lower():
            return key, title, desc
    return None


# --- Ringkasan Bahasa Awam ---
def build_plain_summary(analysis: StockAnalysis) -> str:
    """Generate a concise, beginner-friendly 1-2 sentence Indonesian summary."""
    price_txt = f"Rp {analysis.last_price:,.0f}" if analysis.currency == "IDR" else f"{analysis.last_price:,.2f}"
    sup_txt = f"Rp {analysis.support_20:,.0f}" if analysis.currency == "IDR" else f"{analysis.support_20:,.2f}"
    res_txt = f"Rp {analysis.resistance_20:,.0f}" if analysis.currency == "IDR" else f"{analysis.resistance_20:,.2f}"
    rsi = analysis.rsi_14

    if analysis.recommendation == "STRONG BUY":
        if rsi is not None and rsi > 68:
            return (
                f"Tren {analysis.display_symbol} sedang kuat naik, tapi harga sudah mulai agak panas (RSI {rsi:.0f}). "
                f"Lebih aman cicil beli bertahap atau tunggu koreksi tipis di area {sup_txt}."
            )
        return (
            f"Tren {analysis.display_symbol} sedang kompak menguat dengan momentum sehat. "
            f"Menarik untuk dipantau beli selama bertahan di atas support {sup_txt} dan tetap pasang Stop Loss."
        )
    if analysis.recommendation == "BUY":
        return (
            f"Sinyal {analysis.display_symbol} mulai condong naik. "
            f"Jika tertarik masuk di sekitar {price_txt}, pastikan batas rugi jelas dan targetkan resistance {res_txt}."
        )
    if analysis.recommendation == "HOLD":
        return (
            f"Arah {analysis.display_symbol} masih campuran/sideways (belum tegas naik atau turun). "
            f"Pemula sebaiknya tunggu konfirmasi tembus di atas {res_txt} atau pantulan kuat di dekat {sup_txt}."
        )
    if analysis.recommendation == "SELL":
        return (
            f"Tekanan jual di {analysis.display_symbol} masih lebih besar dari minat beli. "
            f"Sebaiknya tahan dulu keinginan beli (jangan menangkap pisau jatuh) sampai arah membaik."
        )
    return (
        f"Tren {analysis.display_symbol} sedang turun kuat dengan tekanan jual tinggi. "
        f"Pemula sangat disarankan menghindari entry dulu atau amankan modal sesuai rencana Stop Loss."
    )


# --- Checklist Aman Sebelum Beli ---
@dataclass(frozen=True)
class SafetyCheckItem:
    """Single rule evaluation in the pre-buy safety checklist."""

    name: str
    passed: bool
    severity: str  # "ok", "warn", "danger"
    detail: str


@dataclass(frozen=True)
class SafetyCheckReport:
    """Complete beginner pre-buy safety check report for a stock."""

    symbol: str
    display_symbol: str
    company_name: str
    last_price: float
    rating: str  # "AMAN", "HATI-HATI", "BERISIKO"
    passed_count: int
    total_checks: int
    items: list[SafetyCheckItem] = field(default_factory=list)


def evaluate_safety_check(analysis: StockAnalysis) -> SafetyCheckReport:
    """Run beginner-focused IDX risk checks before buying a stock."""
    items: list[SafetyCheckItem] = []

    # 1. Liquidity (daily traded value approximation)
    est_value_rp = analysis.volume * analysis.last_price
    if est_value_rp >= 5_000_000_000:  # >= Rp 5 miliar
        items.append(
            SafetyCheckItem(
                name="Likuiditas Harian",
                passed=True,
                severity="ok",
                detail=f"Likuid (~Rp {est_value_rp / 1e9:,.1f} M/hari). Mudah dibeli/dijual.",
            )
        )
    elif est_value_rp >= 1_000_000_000:  # Rp 1-5 miliar
        items.append(
            SafetyCheckItem(
                name="Likuiditas Harian",
                passed=False,
                severity="warn",
                detail=f"Cukup tipis (~Rp {est_value_rp / 1e9:,.2f} M/hari). Gunakan limit order.",
            )
        )
    else:
        items.append(
            SafetyCheckItem(
                name="Likuiditas Harian",
                passed=False,
                severity="danger",
                detail=f"Sangat sepi (~Rp {est_value_rp / 1e6:,.0f} jt/hari). Rawan nyangkut saat ingin jual!",
            )
        )

    # 2. Trend direction (avoid catching falling knife)
    if analysis.ma_9 is not None and analysis.ma_26 is not None:
        if analysis.last_price >= analysis.ma_9 and analysis.ma_9 >= analysis.ma_26:
            items.append(
                SafetyCheckItem(
                    name="Arah Tren (MA 9/26)",
                    passed=True,
                    severity="ok",
                    detail="Tren naik sehat (Harga ≥ MA9 ≥ MA26).",
                )
            )
        elif analysis.last_price >= analysis.ma_9:
            items.append(
                SafetyCheckItem(
                    name="Arah Tren (MA 9/26)",
                    passed=False,
                    severity="warn",
                    detail="Baru mencoba bangkit (Harga di atas MA9, tapi MA9 masih di bawah MA26).",
                )
            )
        else:
            items.append(
                SafetyCheckItem(
                    name="Arah Tren (MA 9/26)",
                    passed=False,
                    severity="danger",
                    detail="Sedang downtrend (Harga di bawah MA9). Hati-hati menangkap pisau jatuh!",
                )
            )

    # 3. Overbought / FOMO check (RSI & daily spike)
    rsi = analysis.rsi_14
    if analysis.change_pct >= 12.0 or (rsi is not None and rsi >= 75.0):
        detail_parts: list[str] = []
        if analysis.change_pct >= 12.0:
            detail_parts.append(f"naik tajam {analysis.change_pct:+.1f}% hari ini")
        if rsi is not None and rsi >= 75.0:
            detail_parts.append(f"RSI overbought ({rsi:.1f})")
        items.append(
            SafetyCheckItem(
                name="Risiko FOMO / Overbought",
                passed=False,
                severity="danger",
                detail=f"Harga sudah panas ({', '.join(detail_parts)}). Rawan profit taking!",
            )
        )
    elif rsi is not None and rsi >= 68.0:
        items.append(
            SafetyCheckItem(
                name="Risiko FOMO / Overbought",
                passed=False,
                severity="warn",
                detail=f"RSI mulai tinggi ({rsi:.1f}). Hindari kejar harga terlalu atas.",
            )
        )
    else:
        rsi_txt = f"{rsi:.1f}" if rsi is not None else "-"
        items.append(
            SafetyCheckItem(
                name="Risiko FOMO / Overbought",
                passed=True,
                severity="ok",
                detail=f"Belum jenuh beli (RSI {rsi_txt}, perubahan {analysis.change_pct:+.1f}%).",
            )
        )

    # 4. Distance to 20-day resistance
    if analysis.resistance_20 > 0:
        dist_res_pct = (analysis.resistance_20 - analysis.last_price) / analysis.last_price * 100.0
        if dist_res_pct <= 1.5 and analysis.change_pct >= 0:
            items.append(
                SafetyCheckItem(
                    name="Jarak ke Resistance",
                    passed=False,
                    severity="warn",
                    detail=(
                        f"Sangat dekat atap resistance Rp {analysis.resistance_20:,.0f} "
                        f"({dist_res_pct:.1f}% lagi). Tunggu breakout atau koreksi."
                    ),
                )
            )
        else:
            items.append(
                SafetyCheckItem(
                    name="Jarak ke Resistance",
                    passed=True,
                    severity="ok",
                    detail=f"Masih punya ruang ke resistance Rp {analysis.resistance_20:,.0f} ({max(0.0, dist_res_pct):.1f}%).",
                )
            )

    # 5. Risk:Reward Ratio
    risk = analysis.last_price - analysis.stop_loss
    reward = analysis.target_price - analysis.last_price
    if risk > 0 and reward > 0:
        rr = reward / risk
        if rr >= 1.5:
            items.append(
                SafetyCheckItem(
                    name="Risk : Reward (TP vs SL)",
                    passed=True,
                    severity="ok",
                    detail=f"Rasio sehat `1 : {rr:.2f}` (potensi untung ≥ 1,5x risiko).",
                )
            )
        else:
            items.append(
                SafetyCheckItem(
                    name="Risk : Reward (TP vs SL)",
                    passed=False,
                    severity="warn",
                    detail=f"Rasio kurang ideal `1 : {rr:.2f}` (disarankan minimal 1 : 1,5).",
                )
            )
    else:
        items.append(
            SafetyCheckItem(
                name="Risk : Reward (TP vs SL)",
                passed=False,
                severity="danger",
                detail="Struktur TP/SL tidak mendukung posisi BUY saat ini.",
            )
        )

    # 6. OBV Accumulation / Distribution
    if analysis.obv_trend == "Akumulasi":
        items.append(
            SafetyCheckItem(
                name="Arus Volume (OBV)",
                passed=True,
                severity="ok",
                detail="OBV menunjukkan akumulasi (minat beli terjaga).",
            )
        )
    else:
        items.append(
            SafetyCheckItem(
                name="Arus Volume (OBV)",
                passed=False,
                severity="warn",
                detail="OBV cenderung distribusi (minat jual lebih dominan).",
            )
        )

    danger_count = sum(1 for item in items if item.severity == "danger")
    passed_count = sum(1 for item in items if item.passed)
    total_checks = len(items)

    if danger_count >= 2 or passed_count <= 2:
        rating = "BERISIKO"
    elif danger_count == 1 or passed_count < total_checks - 1:
        rating = "HATI-HATI"
    else:
        rating = "AMAN"

    return SafetyCheckReport(
        symbol=analysis.symbol,
        display_symbol=analysis.display_symbol,
        company_name=analysis.company_name,
        last_price=analysis.last_price,
        rating=rating,
        passed_count=passed_count,
        total_checks=total_checks,
        items=items,
    )


# --- Kalkulator Fee Broker, BEP & Average Down ---
@dataclass(frozen=True)
class FeeCalcResult:
    """Result of broker fee and break-even price calculation."""

    entry_price: float
    exit_price: float
    lots: int
    shares: int
    buy_fee_pct: float
    sell_fee_pct: float
    gross_buy: float
    buy_fee: float
    total_cost: float
    gross_sell: float
    sell_fee: float
    net_proceeds: float
    net_pnl_rp: float
    net_pnl_pct: float
    bep_exact: float
    bep_tick: float


def calculate_fee_and_bep(
    entry_price: float,
    exit_price: float,
    lots: int,
    buy_fee_pct: float = 0.15,
    sell_fee_pct: float = 0.25,
) -> FeeCalcResult:
    """Calculate net P&L after IDX broker fees and the break-even selling price."""
    if entry_price <= 0 or exit_price <= 0:
        raise StockDataError("Harga beli dan harga jual harus lebih besar dari 0.")
    if lots <= 0:
        raise StockDataError("Jumlah lot harus lebih besar dari 0.")
    if buy_fee_pct < 0 or sell_fee_pct < 0 or sell_fee_pct >= 100:
        raise StockDataError("Persentase fee broker tidak valid.")

    shares = lots * 100
    gross_buy = shares * entry_price
    buy_fee = gross_buy * (buy_fee_pct / 100.0)
    total_cost = gross_buy + buy_fee

    gross_sell = shares * exit_price
    sell_fee = gross_sell * (sell_fee_pct / 100.0)
    net_proceeds = gross_sell - sell_fee

    net_pnl_rp = net_proceeds - total_cost
    net_pnl_pct = (net_pnl_rp / total_cost * 100.0) if total_cost > 0 else 0.0

    bep_exact = entry_price * (1.0 + buy_fee_pct / 100.0) / (1.0 - sell_fee_pct / 100.0)
    bep_tick = round_idx_tick(bep_exact)
    if bep_tick < bep_exact:
        # Bump up one tick so BEP truly doesn't lose money
        tick = 1.0 if bep_tick < 200 else 2.0 if bep_tick < 500 else 5.0 if bep_tick < 2000 else 10.0 if bep_tick < 5000 else 25.0
        bep_tick += tick

    return FeeCalcResult(
        entry_price=entry_price,
        exit_price=exit_price,
        lots=lots,
        shares=shares,
        buy_fee_pct=buy_fee_pct,
        sell_fee_pct=sell_fee_pct,
        gross_buy=gross_buy,
        buy_fee=buy_fee,
        total_cost=total_cost,
        gross_sell=gross_sell,
        sell_fee=sell_fee,
        net_proceeds=net_proceeds,
        net_pnl_rp=net_pnl_rp,
        net_pnl_pct=net_pnl_pct,
        bep_exact=bep_exact,
        bep_tick=bep_tick,
    )


@dataclass(frozen=True)
class AvgDownResult:
    """Result of average-down simulation."""

    current_lots: int
    current_avg: float
    add_lots: int
    add_price: float
    total_lots: int
    new_avg: float
    new_bep_tick: float
    old_total_cost: float
    add_total_cost: float
    new_total_cost: float
    loss_before_pct: float
    loss_after_pct: float


def calculate_avg_down(
    current_lots: int,
    current_avg: float,
    add_lots: int,
    add_price: float,
    buy_fee_pct: float = 0.15,
    sell_fee_pct: float = 0.25,
) -> AvgDownResult:
    """Simulate average down / average up and compute the new average price and BEP."""
    if current_lots <= 0 or add_lots <= 0:
        raise StockDataError("Jumlah lot lama dan lot tambahan harus lebih besar dari 0.")
    if current_avg <= 0 or add_price <= 0:
        raise StockDataError("Harga rata-rata lama dan harga tambah harus lebih besar dari 0.")

    old_total_cost = current_lots * 100 * current_avg
    add_gross = add_lots * 100 * add_price
    add_total_cost = add_gross * (1.0 + buy_fee_pct / 100.0)
    new_total_cost = old_total_cost + add_total_cost
    total_lots = current_lots + add_lots
    new_avg = new_total_cost / (total_lots * 100)

    bep_exact = new_avg / (1.0 - sell_fee_pct / 100.0)
    new_bep_tick = round_idx_tick(bep_exact)
    if new_bep_tick < bep_exact:
        tick = 1.0 if new_bep_tick < 200 else 2.0 if new_bep_tick < 500 else 5.0 if new_bep_tick < 2000 else 10.0 if new_bep_tick < 5000 else 25.0
        new_bep_tick += tick

    loss_before_pct = ((add_price - current_avg) / current_avg) * 100.0
    loss_after_pct = ((add_price - new_avg) / new_avg) * 100.0

    return AvgDownResult(
        current_lots=current_lots,
        current_avg=current_avg,
        add_lots=add_lots,
        add_price=add_price,
        total_lots=total_lots,
        new_avg=new_avg,
        new_bep_tick=new_bep_tick,
        old_total_cost=old_total_cost,
        add_total_cost=add_total_cost,
        new_total_cost=new_total_cost,
        loss_before_pct=loss_before_pct,
        loss_after_pct=loss_after_pct,
    )


# --- Info Dividen ---
@dataclass(frozen=True)
class DividendInfo:
    """Dividend summary and recent payout history for an IDX stock."""

    symbol: str
    display_symbol: str
    company_name: str
    dividend_yield_pct: float | None
    dividend_rate: float | None
    ex_dividend_date: str | None
    payout_ratio_pct: float | None
    recent_payouts: list[tuple[str, float]] = field(default_factory=list)


def fetch_dividend_info(raw_ticker: str) -> DividendInfo:
    """Fetch dividend yield and recent payout history from Yahoo Finance."""
    symbol = normalize_idx_ticker(raw_ticker)
    try:
        ticker = yf.Ticker(symbol)
        info: dict[str, Any] = ticker.info or {}
        div_series = ticker.dividends
    except Exception as exc:
        logger.exception("Gagal mengambil data dividen untuk %s", symbol)
        raise StockDataError(f"Gagal mengambil data dividen untuk `{symbol}`: {exc}") from exc

    code = display_ticker(symbol)
    company_name = str(info.get("longName") or info.get("shortName") or code)

    raw_yield = info.get("dividendYield")
    div_yield_pct: float | None = None
    if isinstance(raw_yield, (int, float)):
        # yfinance may return either 0.045 (4.5%) or 4.5 depending on version
        div_yield_pct = float(raw_yield * 100.0) if raw_yield < 1.0 else float(raw_yield)

    raw_rate = info.get("dividendRate")
    div_rate = float(raw_rate) if isinstance(raw_rate, (int, float)) else None

    raw_payout = info.get("payoutRatio")
    payout_pct = float(raw_payout * 100.0) if isinstance(raw_payout, (int, float)) else None

    ex_date_str: str | None = None
    raw_ex = info.get("exDividendDate")
    if isinstance(raw_ex, (int, float)) and raw_ex > 0:
        ex_date_str = datetime.fromtimestamp(raw_ex, tz=timezone.utc).strftime("%d %b %Y")

    recent: list[tuple[str, float]] = []
    if div_series is not None and not div_series.empty:
        for idx, amount in div_series.tail(5).iloc[::-1].items():
            date_label = idx.strftime("%d %b %Y") if hasattr(idx, "strftime") else str(idx)[:10]
            recent.append((date_label, float(amount)))

    return DividendInfo(
        symbol=symbol,
        display_symbol=code,
        company_name=company_name,
        dividend_yield_pct=div_yield_pct,
        dividend_rate=div_rate,
        ex_dividend_date=ex_date_str,
        payout_ratio_pct=payout_pct,
        recent_payouts=recent,
    )


# --- Berita Emiten ---
@dataclass(frozen=True)
class NewsItem:
    """Short news item fetched for a stock ticker."""

    title: str
    publisher: str
    link: str
    published_at: str


def fetch_stock_news(raw_ticker: str, limit: int = 5) -> tuple[str, list[NewsItem]]:
    """Fetch recent news headlines for an IDX ticker from Yahoo Finance."""
    symbol = normalize_idx_ticker(raw_ticker)
    try:
        raw_news = yf.Ticker(symbol).news or []
    except Exception as exc:
        logger.exception("Gagal mengambil berita untuk %s", symbol)
        raise StockDataError(f"Gagal mengambil berita untuk `{symbol}`: {exc}") from exc

    items: list[NewsItem] = []
    for entry in raw_news:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content") if isinstance(entry.get("content"), dict) else entry
        title = str(content.get("title") or entry.get("title") or "").strip()
        if not title:
            continue

        pub_obj = content.get("provider") or {}
        if isinstance(pub_obj, dict):
            publisher = str(pub_obj.get("displayName") or entry.get("publisher") or "-")
        else:
            publisher = str(entry.get("publisher") or "-")

        link = ""
        canonical = content.get("canonicalUrl") or content.get("clickThroughUrl") or {}
        if isinstance(canonical, dict) and canonical.get("url"):
            link = str(canonical["url"])
        elif entry.get("link"):
            link = str(entry["link"])

        published_at = "-"
        pub_date = content.get("pubDate")
        pub_ts = entry.get("providerPublishTime")
        if isinstance(pub_date, str) and pub_date:
            published_at = pub_date[:10]
        elif isinstance(pub_ts, (int, float)) and pub_ts > 0:
            published_at = datetime.fromtimestamp(pub_ts, tz=timezone.utc).strftime("%d %b %Y")

        items.append(NewsItem(title=title, publisher=publisher, link=link, published_at=published_at))
        if len(items) >= limit:
            break

    return display_ticker(symbol), items
