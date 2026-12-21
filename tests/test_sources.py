"""Unit tests for multi-source analysis helpers (TradingView comparison, macro tone, RSS sentiment)."""

from __future__ import annotations

from src.sources import (
    MacroQuote,
    TradingViewConsensus,
    analyze_headline_sentiment,
    classify_macro_tone,
    compare_signal_consensus,
    parse_rss_news_xml,
    summarize_news_sentiment,
)


def test_compare_signal_consensus() -> None:
    tv_buy = TradingViewConsensus(
        symbol="BBCA",
        recommendation="STRONG BUY",
        raw_recommendation="STRONG_BUY",
        buy_count=16,
        sell_count=2,
        neutral_count=8,
        osc_recommendation="BUY",
        ma_recommendation="STRONG BUY",
    )
    assert "2/2 Sepakat" in compare_signal_consensus("BUY", tv_buy)
    assert "Campuran" in compare_signal_consensus("HOLD", tv_buy)
    assert "Sinyal Berbeda" in compare_signal_consensus("SELL", tv_buy)
    assert "tidak tersedia" in compare_signal_consensus("BUY", None)


def test_classify_macro_tone() -> None:
    risk_on_quotes = [
        MacroQuote(symbol="^GSPC", label="S&P 500", category="index", price=6000.0, change_pct=1.1),
        MacroQuote(symbol="^HSI", label="Hang Seng", category="index", price=21000.0, change_pct=0.9),
        MacroQuote(symbol="IDR=X", label="USD/IDR", category="currency", price=15800.0, change_pct=-0.4),
    ]
    tone, note = classify_macro_tone(risk_on_quotes)
    assert tone == "RISK-ON"
    assert "S&P 500" in note

    risk_off_quotes = [
        MacroQuote(symbol="^GSPC", label="S&P 500", category="index", price=5800.0, change_pct=-1.5),
        MacroQuote(symbol="^HSI", label="Hang Seng", category="index", price=19500.0, change_pct=-1.2),
        MacroQuote(symbol="IDR=X", label="USD/IDR", category="currency", price=16300.0, change_pct=0.8),
    ]
    tone_off, _ = classify_macro_tone(risk_off_quotes)
    assert tone_off == "RISK-OFF"


def test_headline_sentiment_and_rss_parsing() -> None:
    pos_label, pos_score = analyze_headline_sentiment("BBCA catat laba naik dan bagikan dividen rekor")
    assert pos_label == "POSITIF"
    assert pos_score > 0

    neg_label, neg_score = analyze_headline_sentiment("Saham emiten anjlok dan terkena suspensi BEI karena gagal bayar")
    assert neg_label == "NEGATIF"
    assert neg_score < 0

    xml_sample = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>BBRI cetak laba melonjak dan ekspansi kredit - Kontan</title>
          <link>https://example.com/news1</link>
          <pubDate>Mon, 21 Dec 2026 08:00:00 GMT</pubDate>
          <source url="https://kontan.co.id">Kontan</source>
        </item>
        <item>
          <title>Jadwal RUPS tahunan emiten perbankan</title>
          <link>https://example.com/news2</link>
          <pubDate>Sun, 20 Dec 2026 08:00:00 GMT</pubDate>
          <source url="https://cnbcindonesia.com">CNBC Indonesia</source>
        </item>
      </channel>
    </rss>
    """
    items = parse_rss_news_xml(xml_sample, limit=5)
    assert len(items) == 2
    assert items[0].source == "Kontan"
    assert items[0].sentiment == "POSITIF"
    assert items[1].sentiment == "NETRAL"

    summary = summarize_news_sentiment(items)
    assert summary.label == "POSITIF"
    assert summary.positive_count == 1
    assert summary.neutral_count == 1
    assert summary.negative_count == 0
