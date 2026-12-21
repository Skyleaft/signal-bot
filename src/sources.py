"""Additional free data sources for IDX analysis: TradingView TA, Macro/Commodities, and local RSS news."""

from __future__ import annotations

import logging
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime

import pandas as pd
import yfinance as yf

from src.analyzer import display_ticker, normalize_idx_ticker

logger = logging.getLogger(__name__)

# --- TradingView Technical Analysis Consensus ---
_TV_MAP = {
    "STRONG_BUY": "STRONG BUY",
    "BUY": "BUY",
    "NEUTRAL": "HOLD",
    "SELL": "SELL",
    "STRONG_SELL": "STRONG SELL",
}


@dataclass(frozen=True)
class TradingViewConsensus:
    """Technical consensus snapshot from TradingView (1D timeframe)."""

    symbol: str
    recommendation: str  # Normalized to STRONG BUY / BUY / HOLD / SELL / STRONG SELL
    raw_recommendation: str
    buy_count: int
    sell_count: int
    neutral_count: int
    osc_recommendation: str
    ma_recommendation: str


def _signal_direction(rec: str) -> str:
    upper = rec.upper()
    if "BUY" in upper:
        return "BULLISH"
    if "SELL" in upper:
        return "BEARISH"
    return "NEUTRAL"


def compare_signal_consensus(bot_rec: str, tv: TradingViewConsensus | None) -> str:
    """Compare the bot's signal with TradingView consensus into a readable badge."""
    if tv is None:
        return "TradingView: tidak tersedia"

    bot_dir = _signal_direction(bot_rec)
    tv_dir = _signal_direction(tv.recommendation)
    counts = f"B:{tv.buy_count} / N:{tv.neutral_count} / S:{tv.sell_count}"

    if bot_dir == tv_dir:
        return f"✅ **2/2 Sepakat ({bot_dir})** — TV: `{tv.recommendation}` ({counts})"
    if "NEUTRAL" in {bot_dir, tv_dir}:
        return f"🟡 **Campuran** — TV: `{tv.recommendation}` ({counts})"
    return f"⚠️ **Sinyal Berbeda** — Bot `{bot_rec}` vs TV `{tv.recommendation}` ({counts})"


def fetch_tradingview_consensus(raw_ticker: str) -> TradingViewConsensus | None:
    """Fetch 1D technical consensus from TradingView for an IDX stock.

    Returns None gracefully if tradingview-ta is not installed or the symbol fails.
    """
    try:
        from tradingview_ta import Interval, TA_Handler  # type: ignore[import-untyped]
    except ImportError:
        logger.debug("tradingview-ta belum terpasang; melewati cross-check TradingView.")
        return None

    try:
        norm = normalize_idx_ticker(raw_ticker)
    except Exception:
        return None

    code = display_ticker(norm)
    if code == "IHSG":
        tv_symbol = "COMPOSITE"
    else:
        tv_symbol = code

    try:
        handler = TA_Handler(
            symbol=tv_symbol,
            screener="indonesia",
            exchange="IDX",
            interval=Interval.INTERVAL_1_DAY,
        )
        analysis = handler.get_analysis()
        summary = analysis.summary or {}
        raw_rec = str(summary.get("RECOMMENDATION", "NEUTRAL")).upper()
        osc_raw = str((analysis.oscillators or {}).get("RECOMMENDATION", "NEUTRAL")).upper()
        ma_raw = str((analysis.moving_averages or {}).get("RECOMMENDATION", "NEUTRAL")).upper()

        return TradingViewConsensus(
            symbol=code,
            recommendation=_TV_MAP.get(raw_rec, "HOLD"),
            raw_recommendation=raw_rec,
            buy_count=int(summary.get("BUY", 0)),
            sell_count=int(summary.get("SELL", 0)),
            neutral_count=int(summary.get("NEUTRAL", 0)),
            osc_recommendation=_TV_MAP.get(osc_raw, "HOLD"),
            ma_recommendation=_TV_MAP.get(ma_raw, "HOLD"),
        )
    except Exception as exc:
        logger.debug("Gagal mengambil konsensus TradingView untuk %s: %s", tv_symbol, exc)
        return None


# --- Macro & Commodity Context ---
MACRO_SYMBOLS: list[tuple[str, str, str]] = [
    ("IDR=X", "USD/IDR", "currency"),
    ("^GSPC", "S&P 500", "index"),
    ("^HSI", "Hang Seng", "index"),
    ("GC=F", "Emas (USD/oz)", "commodity"),
    ("CL=F", "Minyak WTI (USD)", "commodity"),
]


@dataclass(frozen=True)
class MacroQuote:
    """Single macro/commodity instrument snapshot."""

    symbol: str
    label: str
    category: str
    price: float
    change_pct: float


@dataclass(frozen=True)
class MacroContext:
    """Global macro and commodity context relevant to IDX trading."""

    quotes: list[MacroQuote] = field(default_factory=list)
    risk_tone: str = "NETRAL"  # "RISK-ON", "NETRAL", "RISK-OFF"
    note: str = ""


def classify_macro_tone(quotes: list[MacroQuote]) -> tuple[str, str]:
    """Derive a simple RISK-ON / NETRAL / RISK-OFF tone for IDX from macro quotes."""
    if not quotes:
        return "NETRAL", "Data makro sementara tidak tersedia."

    score = 0
    notes: list[str] = []
    by_sym = {q.symbol: q for q in quotes}

    sp = by_sym.get("^GSPC")
    if sp is not None:
        if sp.change_pct >= 0.4:
            score += 1
            notes.append("S&P 500 hijau")
        elif sp.change_pct <= -0.6:
            score -= 1
            notes.append("S&P 500 melemah")

    hsi = by_sym.get("^HSI")
    if hsi is not None:
        if hsi.change_pct >= 0.5:
            score += 1
            notes.append("Asia/HSI positif")
        elif hsi.change_pct <= -0.7:
            score -= 1
            notes.append("Asia/HSI tertekan")

    idr = by_sym.get("IDR=X")
    if idr is not None:
        # USD/IDR rising means Rupiah weakening (usually headwind for IDX)
        if idr.change_pct <= -0.25:
            score += 1
            notes.append("Rupiah menguat")
        elif idr.change_pct >= 0.35:
            score -= 1
            notes.append("Rupiah melemah")

    if score >= 2:
        tone = "RISK-ON"
        summary = "Kondisi global mendukung sentimen positif IHSG"
    elif score <= -2:
        tone = "RISK-OFF"
        summary = "Waspadai tekanan eksternal pada IHSG (lebih selektif / kurangi agresivitas)"
    else:
        tone = "NETRAL"
        summary = "Sentimen global relatif campuran"

    if notes:
        summary = f"{summary} ({', '.join(notes)})."
    return tone, summary


def fetch_macro_context() -> MacroContext:
    """Batch-fetch global macro & commodity quotes relevant to IDX."""
    symbols = [item[0] for item in MACRO_SYMBOLS]
    try:
        df = yf.download(
            tickers=symbols,
            period="7d",
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            threads=True,
            progress=False,
        )
    except Exception as exc:
        logger.warning("Gagal mengambil data makro global: %s", exc)
        return MacroContext(quotes=[], risk_tone="NETRAL", note="Gagal memuat data makro.")

    if df is None or df.empty:
        return MacroContext(quotes=[], risk_tone="NETRAL", note="Data makro kosong.")

    is_multi = isinstance(df.columns, pd.MultiIndex)
    quotes: list[MacroQuote] = []
    for sym, label, cat in MACRO_SYMBOLS:
        try:
            series = df[sym]["Close"].dropna() if is_multi else df["Close"].dropna()
            if len(series) < 2:
                continue
            last_val = float(series.iloc[-1])
            prev_val = float(series.iloc[-2])
            if prev_val <= 0:
                continue
            chg_pct = ((last_val - prev_val) / prev_val) * 100.0
            quotes.append(MacroQuote(symbol=sym, label=label, category=cat, price=last_val, change_pct=chg_pct))
        except Exception:
            continue

    tone, note = classify_macro_tone(quotes)
    return MacroContext(quotes=quotes, risk_tone=tone, note=note)


def format_macro_lines(ctx: MacroContext) -> str:
    """Format macro quotes into concise Discord markdown lines."""
    if not ctx.quotes:
        return "Data makro sementara tidak tersedia."
    lines: list[str] = []
    for q in ctx.quotes:
        icon = "🟢" if q.change_pct >= 0 else "🔴"
        if q.symbol == "IDR=X":
            # Show Rupiah direction clearly
            icon = "🟢" if q.change_pct <= 0 else "🔴"
        price_fmt = f"{q.price:,.0f}" if q.price >= 1000 else f"{q.price:,.2f}"
        lines.append(f"{icon} **{q.label}:** `{price_fmt}` (`{q.change_pct:+.2f}%`)")
    return "\n".join(lines)


# --- Local Indonesian Financial News RSS + Keyword Sentiment ---
_POS_KEYWORDS = (
    "laba naik", "laba melonjak", "rekor", "dividen", "ekspansi", "akuisisi",
    "buyback", "menguat", "rebound", "breakout", "tumbuh", "cuan", "surplus",
    "kontrak baru", "pendapatan naik", "rekomendasi beli", "prospek cerah",
    "upgrade", "surge", "rally", "profit", "beat", "growth",
)
_NEG_KEYWORDS = (
    "rugi", "anjlok", "ambruk", "suspensi", "pkpu", "pailit", "gagal bayar",
    "uma", "koreksi tajam", "melemah", "tertekan", "turun tajam", "pangkas",
    "utang", "defisit", "gugatan", "investigasi", "fraud", "downgrade",
    "loss", "plunge", "drop", "warning", "default",
)


@dataclass(frozen=True)
class LocalNewsItem:
    """News headline from Indonesian RSS feed with keyword sentiment."""

    title: str
    source: str
    link: str
    published_at: str
    sentiment: str  # "POSITIF", "NETRAL", "NEGATIF"
    sentiment_score: int


@dataclass(frozen=True)
class SentimentSummary:
    """Aggregate sentiment across a list of headlines."""

    label: str  # "POSITIF", "NETRAL", "NEGATIF"
    positive_count: int
    neutral_count: int
    negative_count: int
    net_score: int


def analyze_headline_sentiment(title: str) -> tuple[str, int]:
    """Score a news headline using Indonesian & English financial keywords."""
    text = re.sub(r"\s+", " ", title.lower())
    pos_hits = sum(1 for kw in _POS_KEYWORDS if kw in text)
    neg_hits = sum(1 for kw in _NEG_KEYWORDS if kw in text)
    score = pos_hits - neg_hits
    if score > 0:
        return "POSITIF", score
    if score < 0:
        return "NEGATIF", score
    return "NETRAL", 0


def summarize_news_sentiment(items: list[LocalNewsItem]) -> SentimentSummary:
    """Summarize aggregate sentiment from a list of LocalNewsItem entries."""
    pos = sum(1 for i in items if i.sentiment == "POSITIF")
    neg = sum(1 for i in items if i.sentiment == "NEGATIF")
    neu = len(items) - pos - neg
    net = sum(i.sentiment_score for i in items)
    if net > 0:
        label = "POSITIF"
    elif net < 0:
        label = "NEGATIF"
    else:
        label = "NETRAL"
    return SentimentSummary(
        label=label,
        positive_count=pos,
        neutral_count=neu,
        negative_count=neg,
        net_score=net,
    )


def parse_rss_news_xml(xml_bytes: bytes, limit: int = 5) -> list[LocalNewsItem]:
    """Parse RSS XML bytes into LocalNewsItem objects with sentiment scoring."""
    root = ET.fromstring(xml_bytes)
    items: list[LocalNewsItem] = []

    for elem in root.findall(".//item"):
        raw_title = (elem.findtext("title") or "").strip()
        if not raw_title:
            continue
        source_text = (elem.findtext("source") or "").strip()
        # Google News often appends " - Publisher" to titles
        title = raw_title
        if not source_text and " - " in raw_title:
            parts = raw_title.rsplit(" - ", 1)
            title, source_text = parts[0].strip(), parts[1].strip()
        elif source_text and title.endswith(f" - {source_text}"):
            title = title[: -(len(source_text) + 3)].strip()

        link = (elem.findtext("link") or "").strip()
        pub_raw = (elem.findtext("pubDate") or "").strip()
        pub_date = "-"
        if pub_raw:
            try:
                pub_date = parsedate_to_datetime(pub_raw).strftime("%d %b %Y")
            except Exception:
                pub_date = pub_raw[:16]

        sentiment, score = analyze_headline_sentiment(title)
        items.append(
            LocalNewsItem(
                title=title,
                source=source_text or "Media Lokal",
                link=link,
                published_at=pub_date,
                sentiment=sentiment,
                sentiment_score=score,
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_local_news_rss(raw_ticker: str, limit: int = 5, timeout: float = 8.0) -> tuple[str, list[LocalNewsItem]]:
    """Fetch recent Indonesian financial news via Google News ID RSS for an IDX ticker."""
    norm = normalize_idx_ticker(raw_ticker)
    code = display_ticker(norm)
    query = urllib.parse.quote_plus(f"{code} saham BEI OR IDX")
    url = f"https://news.google.com/rss/search?q={query}&hl=id&gl=ID&ceid=ID:id"

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; IDXSignalBot/1.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            xml_bytes = resp.read()
        return code, parse_rss_news_xml(xml_bytes, limit=limit)
    except Exception as exc:
        logger.warning("Gagal mengambil RSS berita lokal untuk %s: %s", code, exc)
        return code, []
