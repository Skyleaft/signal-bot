"""Discord Bot for Indonesian Stock (IDX / BEI) analysis and BUY/SELL/HOLD signals."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from src.analyzer import (
    BSJPCandidate,
    StockAnalysis,
    StockDataError,
    analyze_stock,
    apply_screener_filter,
    backtest_stock,
    calculate_lot_plan,
    display_ticker,
    fetch_latest_prices,
    find_stocks_in_price_range,
    normalize_idx_ticker,
    screen_bsjp,
)
from src.beginner import (
    IDX_GLOSSARY,
    build_plain_summary,
    calculate_avg_down,
    calculate_fee_and_bep,
    evaluate_safety_check,
    fetch_dividend_info,
    fetch_stock_news,
    lookup_glossary,
)
from src.branding import apply_stock_branding, score_bar, signal_strength_bar
from src.chart import generate_analysis_chart
from src.config import DISCLAIMER_TEXT, IDX_CATEGORIES, IDX_STOCK_UNIVERSE, Settings
from src.sources import (
    MacroContext,
    TradingViewConsensus,
    compare_signal_consensus,
    fetch_local_news_rss,
    fetch_macro_context,
    fetch_tradingview_consensus,
    format_macro_lines,
    summarize_news_sentiment,
)
from src.storage import (
    BotStorage,
    DEFAULT_PAPER_CASH,
    calculate_lots_from_modal,
    calculate_sell_lots_from_pct,
)
from src.views import (
    BSJPActionView,
    MacroActionView,
    PortfolioActionView,
    StockActionView,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("idx-signal-bot")
JAKARTA_TZ = ZoneInfo("Asia/Jakarta")


def _fmt_price(value: float | None, currency: str = "IDR") -> str:
    if value is None:
        return "-"
    prefix = "Rp " if currency == "IDR" else ""
    return f"{prefix}{value:,.0f}" if value >= 10 else f"{prefix}{value:,.2f}"


def _fmt_market_cap(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 1e12:
        return f"Rp {value / 1e12:,.2f} T"
    if value >= 1e9:
        return f"Rp {value / 1e9:,.2f} M"
    return f"Rp {value:,.0f}"


def _rec_style(recommendation: str) -> tuple[discord.Color, str]:
    if "BUY" in recommendation:
        return discord.Color.green(), "🟢"
    if "SELL" in recommendation:
        return discord.Color.red(), "🔴"
    return discord.Color.gold(), "🟡"


def build_analysis_embed(
    analysis: StockAnalysis,
    tv: TradingViewConsensus | None = None,
) -> discord.Embed:
    """Build a rich Discord Embed from StockAnalysis."""
    color, badge = _rec_style(analysis.recommendation)
    sign = "+" if analysis.change >= 0 else ""

    embed = discord.Embed(
        title=f"{badge} {analysis.display_symbol} — {analysis.company_name}",
        description=(
            f"**Rekomendasi:** `{analysis.recommendation}` "
            f"(Skor: `{analysis.score:+d}/{analysis.max_score}` | Keyakinan: `{analysis.confidence_pct}%`)\n"
            f"**Kekuatan Sinyal:** {signal_strength_bar(analysis.score, analysis.max_score)}\n"
            f"**Sektor:** {analysis.sector}\n\n"
            f"💡 **Ringkasan Pemula:** {build_plain_summary(analysis)}"
        ),
        color=color,
    )
    apply_stock_branding(embed, analysis.display_symbol, author_label=f"Analisis Teknikal • {analysis.display_symbol}")

    embed.add_field(
        name="Harga & Pergerakan",
        value=(
            f"**Harga:** {_fmt_price(analysis.last_price, analysis.currency)}\n"
            f"**Perubahan:** {sign}{analysis.change:,.0f} ({sign}{analysis.change_pct:.2f}%)\n"
            f"**Volume:** {analysis.volume:,}"
        ),
        inline=True,
    )

    rsi_text = f"{analysis.rsi_14:.1f}" if analysis.rsi_14 is not None else "-"
    mfi_text = f"{analysis.mfi_14:.1f}" if analysis.mfi_14 is not None else "-"
    ma9_text = _fmt_price(analysis.ma_9, analysis.currency)
    ma26_text = _fmt_price(analysis.ma_26, analysis.currency)
    embed.add_field(
        name="Indikator Teknikal",
        value=(
            f"**RSI / MFI (14):** {rsi_text} / {mfi_text}\n"
            f"**MA 9 / MA 26:** {ma9_text} / {ma26_text}\n"
            f"**MA Cross:** {analysis.ma_cross_status}\n"
            f"**OBV:** {analysis.obv_trend}"
        ),
        inline=True,
    )

    embed.add_field(
        name="Level Kunci & Risiko",
        value=(
            f"**Support (20D):** {_fmt_price(analysis.support_20, analysis.currency)}\n"
            f"**Resistance (20D):** {_fmt_price(analysis.resistance_20, analysis.currency)}\n"
            f"**Target / SL:** {_fmt_price(analysis.target_price, analysis.currency)} / "
            f"{_fmt_price(analysis.stop_loss, analysis.currency)}"
        ),
        inline=True,
    )

    if any(v is not None for v in (analysis.pe_ratio, analysis.pb_ratio, analysis.market_cap)):
        pe_text = f"{analysis.pe_ratio:.2f}x" if analysis.pe_ratio is not None else "-"
        pb_text = f"{analysis.pb_ratio:.2f}x" if analysis.pb_ratio is not None else "-"
        embed.add_field(
            name="Ringkasan Fundamental",
            value=(
                f"**PER:** {pe_text} | **PBV:** {pb_text}\n"
                f"**Market Cap:** {_fmt_market_cap(analysis.market_cap)}"
            ),
            inline=False,
        )

    reasons_text = "\n".join(f"• {r}" for r in analysis.reasons) if analysis.reasons else "-"
    embed.add_field(name="Alasan Sinyal", value=reasons_text, inline=False)
    if tv is not None:
        embed.add_field(
            name="Cross-Check Multi-Sumber (TradingView 1D)",
            value=(
                f"{compare_signal_consensus(analysis.recommendation, tv)}\n"
                f"Oscillators: `{tv.osc_recommendation}` | Moving Averages: `{tv.ma_recommendation}`"
            ),
            inline=False,
        )
    embed.set_footer(text=DISCLAIMER_TEXT)
    return embed


def _bsjp_badge(status: str) -> str:
    if status == "LAYAK BSJP":
        return "🟢"
    if status == "PANTAU":
        return "🟡"
    return "🔴"


def build_bsjp_embed(
    candidates: list[BSJPCandidate],
    kategori: str,
    min_score: int,
    total_scanned: int,
    title_prefix: str = "🌅 Screener BSJP (Beli Sore Jual Pagi)",
    macro: MacroContext | None = None,
) -> discord.Embed:
    """Build a Discord Embed summarizing BSJP screening candidates."""
    if not candidates:
        embed = discord.Embed(
            title=f"{title_prefix} — {kategori.upper()}",
            description=(
                f"Belum ada saham yang memenuhi kriteria BSJP (skor ≥ `{min_score}/10`) "
                f"dari `{total_scanned}` saham yang dipindai."
            ),
            color=discord.Color.gold(),
        )
        embed.set_footer(text="Waktu ideal entry BSJP: 15:30–15:50 WIB | Exit pagi: 09:00–09:30 WIB. " + DISCLAIMER_TEXT)
        return embed

    lines: list[str] = []
    for c in candidates:
        badge = _bsjp_badge(c.status)
        lines.append(
            f"{badge} **{c.display_symbol}** (`{c.bsjp_score}/{c.max_bsjp_score}` • {c.status})\n"
            f"   Harga **{_fmt_price(c.entry_price)}** (`{c.change_pct:+.2f}%`) | "
            f"Close/High `{c.close_position_pct:.0f}%` | Vol `{c.volume_ratio:.1f}x`\n"
            f"   TP **{_fmt_price(c.tp_price)}** (`{c.tp_pct:+.1f}%`) | "
            f"SL **{_fmt_price(c.sl_price)}** (`{c.sl_pct:+.1f}%`) | R:R `1:{c.risk_reward:.2f}`"
        )

    has_layak = any(c.status == "LAYAK BSJP" for c in candidates)
    embed = discord.Embed(
        title=f"{title_prefix} — {kategori.upper()}",
        description="\n\n".join(lines),
        color=discord.Color.green() if has_layak else discord.Color.gold(),
    )

    top = candidates[0]
    apply_stock_branding(
        embed,
        top.display_symbol,
        author_label=f"BSJP Screener • Top: {top.display_symbol}",
    )
    if top.signals:
        embed.add_field(
            name=f"⭐ Alasan Kandidat Teratas ({top.display_symbol}) {score_bar(top.bsjp_score, top.max_bsjp_score, length=5)}",
            value="\n".join(f"• {s}" for s in top.signals[:5]),
            inline=False,
        )

    if macro is not None and macro.quotes:
        tone_icon = "🟢" if macro.risk_tone == "RISK-ON" else ("🔴" if macro.risk_tone == "RISK-OFF" else "🟡")
        embed.add_field(
            name=f"{tone_icon} Konteks Global ({macro.risk_tone})",
            value=f"{macro.note}\n{format_macro_lines(macro)}",
            inline=False,
        )

    embed.set_footer(
        text=(
            f"Dipindai: {total_scanned} saham | Entry ideal: 15:30–15:50 WIB | Exit pagi: 09:00–09:30 WIB. "
            + DISCLAIMER_TEXT
        )
    )
    return embed


def build_paper_eod_embed(
    storage: BotStorage,
    user_id: int,
    display_name: str,
    latest_prices: dict[str, float],
    date_str: str,
    title_prefix: str = "📊 Ringkasan Akhir Pasar (Simulasi)",
    save_snapshot: bool = False,
) -> discord.Embed:
    """Build an end-of-day paper trading summary embed with daily & total P&L."""
    pf = storage.get_paper_portfolio(user_id)
    total_market_val = 0.0
    pos_lines: list[str] = []

    for pos in pf.positions:
        cur_price = latest_prices.get(pos.symbol, pos.avg_price)
        market_val = pos.lots * 100 * cur_price
        cost_val = pos.lots * 100 * pos.avg_price
        pnl_rp = market_val - cost_val
        pnl_pct = (pnl_rp / cost_val * 100.0) if cost_val > 0 else 0.0
        total_market_val += market_val
        icon = "🟢" if pnl_rp >= 0 else "🔴"
        pos_lines.append(
            f"{icon} **{display_ticker(pos.symbol)}** `{pos.lots:,} lot` | "
            f"Avg {_fmt_price(pos.avg_price)} → {_fmt_price(cur_price)} | "
            f"`Rp {pnl_rp:+,.0f}` (`{pnl_pct:+.2f}%`)"
        )

    equity = pf.cash + total_market_val
    total_pnl_rp = equity - pf.initial_cash
    total_pnl_pct = (total_pnl_rp / pf.initial_cash * 100.0) if pf.initial_cash > 0 else 0.0

    prev_snap = storage.get_previous_snapshot(user_id, date_str)
    if prev_snap is not None and prev_snap.equity > 0:
        daily_pnl_rp = equity - prev_snap.equity
        daily_pnl_pct = (daily_pnl_rp / prev_snap.equity) * 100.0
        daily_line = f"`Rp {daily_pnl_rp:+,.0f}` (`{daily_pnl_pct:+.2f}%` vs {prev_snap.date_str})"
    else:
        daily_line = f"`Rp {total_pnl_rp:+,.0f}` (`{total_pnl_pct:+.2f}%` — hari pertama snapshot)"

    if save_snapshot:
        storage.save_daily_snapshot(user_id, date_str, equity, pf.cash, total_market_val)

    open_orders = storage.get_user_orders(user_id, status="OPEN", limit=10)
    filled_today = [
        o
        for o in storage.get_user_orders(user_id, status="FILLED", limit=20)
        if o.filled_at and o.filled_at.startswith(date_str)
    ]

    color = discord.Color.green() if total_pnl_rp >= 0 else discord.Color.red()
    embed = discord.Embed(
        title=f"{title_prefix} — {display_name}",
        description=(
            f"**Tanggal:** `{date_str}`\n"
            f"**Total Ekuitas:** **Rp {equity:,.0f}**\n"
            f"**P&L Hari Ini:** {daily_line}\n"
            f"**P&L Total (vs modal):** `Rp {total_pnl_rp:+,.0f}` (`{total_pnl_pct:+.2f}%`)\n"
            f"**Kas:** Rp {pf.cash:,.0f} | **Nilai Saham:** Rp {total_market_val:,.0f}"
        ),
        color=color,
    )
    if pf.positions:
        top_sym = pf.positions[0].symbol
        apply_stock_branding(embed, top_sym, author_label=f"Simulasi EOD • {display_name}")

    embed.add_field(
        name=f"Posisi Terbuka ({len(pf.positions)})",
        value="\n".join(pos_lines) if pos_lines else "Tidak ada posisi terbuka (100% kas).",
        inline=False,
    )
    if filled_today:
        filled_lines = [
            f"• **#{o.id} {o.side} {display_ticker(o.symbol)}** `{o.lots:,} lot` @ {_fmt_price(o.filled_price or o.limit_price)}"
            for o in filled_today[:5]
        ]
        embed.add_field(name=f"Limit Order Terisi Hari Ini ({len(filled_today)})", value="\n".join(filled_lines), inline=False)
    if open_orders:
        open_lines = [
            f"• **#{o.id} {o.side} {display_ticker(o.symbol)}** `{o.lots:,} lot` @ {_fmt_price(o.limit_price)}"
            for o in open_orders[:5]
        ]
        embed.add_field(name=f"Limit Order Masih OPEN ({len(open_orders)})", value="\n".join(open_lines), inline=False)

    embed.set_footer(text="Mode Simulasi mengikuti harga pasar asli BEI (bukan uang asli).")
    return embed


def is_idx_market_hours(now: datetime | None = None) -> bool:
    """Return True during IDX (BEI) trading hours in WIB with a small buffer."""
    current = (now or datetime.now(JAKARTA_TZ)).astimezone(JAKARTA_TZ)
    weekday = current.weekday()
    if weekday >= 5:  # Saturday / Sunday
        return False

    minute_of_day = current.hour * 60 + current.minute
    if weekday == 4:  # Friday: 09:00-11:30 & 14:00-16:15 WIB (+5m buffer)
        return (8 * 60 + 55 <= minute_of_day <= 11 * 60 + 35) or (
            13 * 60 + 55 <= minute_of_day <= 16 * 60 + 20
        )
    # Mon-Thu: 09:00-12:00 & 13:30-16:15 WIB (+5m buffer)
    return (8 * 60 + 55 <= minute_of_day <= 12 * 60 + 5) or (
        13 * 60 + 25 <= minute_of_day <= 16 * 60 + 20
    )


class IDXStockBot(commands.Bot):
    """Discord bot with slash commands and background alerts for Indonesian stocks."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix=settings.command_prefix, intents=intents)
        self.settings = settings
        self.storage = BotStorage(settings.db_path)
        self._last_daily_slot: str | None = None
        self._price_cache: dict[str, tuple[float, float]] = {}  # symbol -> (price, monotonic_ts)

    async def _fetch_prices_cached(
        self,
        symbols: list[str],
        ttl_seconds: float = 90.0,
    ) -> dict[str, float]:
        """Fetch latest prices with a short in-memory TTL cache shared across loops."""
        now_ts = time.monotonic()
        result: dict[str, float] = {}
        missing: list[str] = []

        for sym in dict.fromkeys(symbols):
            cached = self._price_cache.get(sym)
            if cached is not None and (now_ts - cached[1]) < ttl_seconds:
                result[sym] = cached[0]
            else:
                missing.append(sym)

        if missing:
            fetched = await asyncio.to_thread(fetch_latest_prices, missing)
            fetched_ts = time.monotonic()
            for sym, price in fetched.items():
                self._price_cache[sym] = (price, fetched_ts)
                result[sym] = price

        return result

    async def setup_hook(self) -> None:
        if self.settings.guild_id:
            guild = discord.Object(id=self.settings.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Slash commands synced to guild %s", self.settings.guild_id)
        else:
            await self.tree.sync()
            logger.info("Slash commands synced globally")

        self.alert_checker_loop.start()
        self.paper_order_checker_loop.start()
        self.daily_summary_loop.start()

    async def close(self) -> None:
        self.alert_checker_loop.cancel()
        self.paper_order_checker_loop.cancel()
        self.daily_summary_loop.cancel()
        self.storage.close()
        await super().close()

    async def on_ready(self) -> None:
        logger.info("Bot login sebagai %s (ID: %s)", self.user, self.user.id if self.user else "-")

    @tasks.loop(minutes=5)
    async def alert_checker_loop(self) -> None:
        """Periodically check active price alerts during IDX market hours."""
        if not is_idx_market_hours():
            return
        alerts = self.storage.get_active_alerts()
        if not alerts:
            return

        symbols = sorted({a.symbol for a in alerts})
        try:
            prices = await self._fetch_prices_cached(symbols)
        except Exception:
            logger.warning("Gagal memeriksa harga untuk alert loop.")
            return

        for alert in alerts:
            price = prices.get(alert.symbol)
            if price is None:
                continue
            hit = (
                (alert.condition == "above" and price >= alert.target_price)
                or (alert.condition == "below" and price <= alert.target_price)
            )
            if not hit:
                continue

            self.storage.mark_alert_triggered(alert.id)
            channel = self.get_channel(alert.channel_id)
            if isinstance(channel, discord.abc.Messageable):
                cond_label = "naik menembus" if alert.condition == "above" else "turun menyentuh"
                code = display_ticker(alert.symbol)
                await channel.send(
                    f"🔔 <@{alert.user_id}> **Price Alert #{alert.id} Terpenuhi!**\n"
                    f"Saham **{code}** {cond_label} target **{_fmt_price(alert.target_price)}** "
                    f"(Harga saat ini: **{_fmt_price(price)}**)."
                )

    @alert_checker_loop.before_loop
    async def before_alert_checker(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(minutes=5)
    async def paper_order_checker_loop(self) -> None:
        """Periodically match OPEN paper trading limit orders during IDX market hours."""
        if not is_idx_market_hours():
            return
        open_orders = self.storage.get_open_orders()
        if not open_orders:
            return

        symbols = sorted({o.symbol for o in open_orders})
        try:
            prices = await self._fetch_prices_cached(symbols)
        except Exception:
            logger.warning("Gagal memeriksa harga pasar untuk paper limit order loop.")
            return

        if not prices:
            return

        outcomes = await asyncio.to_thread(self.storage.match_limit_orders, prices)
        for order, tx, err in outcomes:
            channel = self.get_channel(order.channel_id)
            if not isinstance(channel, discord.abc.Messageable):
                continue
            code = display_ticker(order.symbol)
            if tx is not None:
                badge = "🟢" if order.side == "BUY" else "🔴"
                pnl_txt = f"\n**P&L Realisasi:** `Rp {tx.realized_pnl:+,.0f}`" if tx.realized_pnl is not None else ""
                embed = discord.Embed(
                    title=f"{badge} Limit Order #{order.id} TERISI — {order.side} {code}",
                    description=(
                        f"<@{order.user_id}>\n"
                        f"**Jumlah:** `{tx.lots:,} lot` ({tx.lots * 100:,} lembar)\n"
                        f"**Harga Limit:** {_fmt_price(order.limit_price)}\n"
                        f"**Harga Eksekusi:** **{_fmt_price(tx.price)}**\n"
                        f"**Fee Broker:** Rp {tx.fee:,.0f}{pnl_txt}"
                    ),
                    color=discord.Color.green() if order.side == "BUY" or (tx.realized_pnl or 0) >= 0 else discord.Color.red(),
                )
                apply_stock_branding(embed, code, author_label=f"Simulasi Limit Order • {code}")
                embed.set_footer(text="Dieksekusi otomatis mengikuti harga pasar asli BEI.")
                try:
                    await channel.send(content=f"<@{order.user_id}>", embed=embed)
                except Exception:
                    logger.warning("Gagal mengirim notifikasi limit order #%s", order.id)
            elif err:
                try:
                    await channel.send(
                        f"⚠️ <@{order.user_id}> **Limit Order #{order.id} ({order.side} {code}) dibatalkan otomatis:** {err}"
                    )
                except Exception:
                    logger.warning("Gagal mengirim notifikasi pembatalan order #%s", order.id)

    @paper_order_checker_loop.before_loop
    async def before_paper_order_checker(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(minutes=1)
    async def daily_summary_loop(self) -> None:
        """Send scheduled daily IDX summary at 09:05, 15:35 (BSJP), and 16:15 WIB on weekdays."""
        now = datetime.now(JAKARTA_TZ)
        if now.weekday() >= 5:  # Saturday / Sunday
            return

        hhmm = now.strftime("%H:%M")
        if hhmm not in {"09:05", "15:35", "16:15"}:
            return

        slot_key = f"{now.strftime('%Y-%m-%d')}_{hhmm}"
        if self._last_daily_slot == slot_key:
            return
        self._last_daily_slot = slot_key

        channels = self.storage.get_daily_channels()
        if not channels:
            return

        if hhmm == "15:35":
            try:
                (candidates, total_scanned), macro = await asyncio.gather(
                    asyncio.to_thread(screen_bsjp, None, None, None, 5, 5, "3mo"),
                    asyncio.to_thread(fetch_macro_context),
                )
            except Exception:
                logger.warning("Gagal menjalankan screener BSJP terjadwal.")
                return

            embed = build_bsjp_embed(
                candidates=candidates,
                kategori="SEMUA",
                min_score=5,
                total_scanned=total_scanned,
                title_prefix="🌅 Sinyal BSJP Sore (15:35 WIB)",
                macro=macro,
            )
            bsjp_view = (
                BSJPActionView(self.storage, candidates[0].display_symbol, build_analysis_embed)
                if candidates
                else None
            )
            for ch_id in channels:
                channel = self.get_channel(ch_id)
                if isinstance(channel, discord.abc.Messageable):
                    try:
                        await channel.send(embed=embed, view=bsjp_view)
                    except Exception:
                        logger.warning("Gagal mengirim sinyal BSJP ke channel %s", ch_id)
            return

        tickers = ["IHSG", *IDX_CATEGORIES["bluechip"][:6]]
        macro_task = asyncio.to_thread(fetch_macro_context)
        results = await asyncio.gather(
            *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
            return_exceptions=True,
        )
        macro = await macro_task
        valid = [r for r in results if isinstance(r, StockAnalysis)]
        if not valid:
            return

        session_label = "Pembukaan Sesi I (09:05 WIB)" if hhmm == "09:05" else "Penutupan Bursa (16:15 WIB)"
        lines: list[str] = []
        for item in valid:
            _, badge = _rec_style(item.recommendation)
            sign = "+" if item.change_pct >= 0 else ""
            lines.append(
                f"{badge} **{item.display_symbol}** — {_fmt_price(item.last_price)} "
                f"({sign}{item.change_pct:.2f}%) | MA Cross: `{item.ma_cross_status}` | **{item.recommendation}**"
            )

        embed = discord.Embed(
            title=f"🗞️ Ringkasan Pasar BEI — {session_label}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        if macro.quotes:
            tone_icon = "🟢" if macro.risk_tone == "RISK-ON" else ("🔴" if macro.risk_tone == "RISK-OFF" else "🟡")
            embed.add_field(
                name=f"{tone_icon} Konteks Global ({macro.risk_tone})",
                value=f"{macro.note}\n{format_macro_lines(macro)}",
                inline=False,
            )
        embed.set_footer(text=DISCLAIMER_TEXT)

        for ch_id in channels:
            channel = self.get_channel(ch_id)
            if isinstance(channel, discord.abc.Messageable):
                try:
                    await channel.send(embed=embed)
                except Exception:
                    logger.warning("Gagal mengirim ringkasan harian ke channel %s", ch_id)

        # End-of-Day Paper Trading Summary at 16:15 WIB
        if hhmm == "16:15":
            today_str = now.strftime("%Y-%m-%d")
            accounts = self.storage.get_active_paper_accounts()
            if accounts:
                # Match any remaining open limit orders against closing prices first
                open_orders = self.storage.get_open_orders()
                all_syms: set[str] = {o.symbol for o in open_orders}
                for uid, _ in accounts:
                    pf = self.storage.get_paper_portfolio(uid)
                    all_syms.update(p.symbol for p in pf.positions)

                latest_prices: dict[str, float] = {}
                if all_syms:
                    try:
                        latest_prices = await asyncio.to_thread(fetch_latest_prices, sorted(all_syms))
                    except Exception:
                        logger.warning("Gagal mengambil harga penutupan untuk EOD simulasi.")

                if open_orders and latest_prices:
                    self.storage.match_limit_orders(latest_prices)

                for uid, notify_ch in accounts:
                    target_ch_id = notify_ch or (channels[0] if channels else None)
                    if target_ch_id is None:
                        continue
                    target_ch = self.get_channel(target_ch_id)
                    if not isinstance(target_ch, discord.abc.Messageable):
                        continue
                    try:
                        user_obj = self.get_user(uid)
                        label = user_obj.display_name if user_obj is not None else f"Trader {uid}"
                        eod_embed = build_paper_eod_embed(
                            storage=self.storage,
                            user_id=uid,
                            display_name=label,
                            latest_prices=latest_prices,
                            date_str=today_str,
                            title_prefix="🌙 Ringkasan Akhir Pasar (16:15 WIB)",
                            save_snapshot=True,
                        )
                        pf_view = PortfolioActionView(
                            storage=self.storage,
                            user_id=uid,
                            display_name=label,
                            build_eod_embed_fn=build_paper_eod_embed,
                        )
                        await target_ch.send(content=f"<@{uid}>", embed=eod_embed, view=pf_view)
                    except Exception:
                        logger.warning("Gagal mengirim ringkasan EOD simulasi untuk user %s", uid)

    @daily_summary_loop.before_loop
    async def before_daily_summary(self) -> None:
        await self.wait_until_ready()


async def ticker_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Provide autocomplete suggestions for IDX stock tickers."""
    query = current.strip().upper().lstrip("$")
    choices: list[app_commands.Choice[str]] = []
    for code, name in IDX_STOCK_UNIVERSE.items():
        if not query or query in code or query in name.upper():
            label = f"{code} — {name}"[:100]
            choices.append(app_commands.Choice(name=label, value=code))
            if len(choices) >= 25:
                break
    return choices


async def glossary_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Provide autocomplete suggestions for IDX trading glossary terms."""
    q = current.strip().lower()
    choices: list[app_commands.Choice[str]] = []
    for key, (title, _) in IDX_GLOSSARY.items():
        if not q or q in key.lower() or q in title.lower():
            choices.append(app_commands.Choice(name=title[:100], value=key))
            if len(choices) >= 25:
                break
    return choices


class SimulasiGroup(app_commands.Group):
    """Slash command group for virtual IDX paper trading."""

    def __init__(self, storage: BotStorage) -> None:
        super().__init__(name="simulasi", description="Paper trading saham BEI dengan modal virtual (tanpa risiko)")
        self.storage = storage

    @app_commands.command(name="beli", description="Beli saham virtual pakai jumlah lot ATAU nominal modal (auto-hitung lot)")
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        lot="Jumlah lot yang ingin dibeli (opsional jika mengisi modal)",
        modal="Nominal Rupiah yang ingin dibelikan (contoh: 500000 → auto hitung lot)",
        harga="Opsional: harga beli custom (kosongkan untuk pakai harga pasar terbaru)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def beli(
        self,
        interaction: discord.Interaction,
        kode_saham: str,
        lot: app_commands.Range[int, 1, 100000] | None = None,
        modal: app_commands.Range[int, 10000, 100000000000] | None = None,
        harga: app_commands.Range[int, 1, 1000000] | None = None,
    ) -> None:
        if lot is None and modal is None:
            await interaction.response.send_message(
                "⚠️ Isi salah satu parameter: **`lot`** atau **`modal`** (contoh: `modal: 500000` untuk auto-hitung lot).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        try:
            symbol = normalize_idx_ticker(kode_saham)
            if harga is not None:
                exec_price = float(harga)
            else:
                prices = await asyncio.to_thread(fetch_latest_prices, [symbol])
                exec_price = prices.get(symbol, 0.0)
                if exec_price <= 0:
                    await interaction.followup.send(f"⚠️ Harga pasar untuk `{symbol}` tidak ditemukan.", ephemeral=True)
                    return

            auto_note = ""
            if lot is not None:
                final_lots = int(lot)
            else:
                final_lots = calculate_lots_from_modal(float(modal), exec_price)
                cost_1_lot = exec_price * 100 * 1.0015
                if final_lots <= 0:
                    await interaction.followup.send(
                        f"⚠️ Modal **Rp {modal:,.0f}** belum cukup untuk 1 lot **{display_ticker(symbol)}** "
                        f"di harga {_fmt_price(exec_price)} (butuh minimal **Rp {cost_1_lot:,.0f}** termasuk fee 0,15%).",
                        ephemeral=True,
                    )
                    return
                auto_note = f"\n*(Auto-hitung dari modal Rp {modal:,.0f} → `{final_lots:,} lot`)*"

            tx = self.storage.paper_buy(interaction.user.id, symbol, final_lots, exec_price)
            self.storage.set_paper_notify_channel(interaction.user.id, interaction.channel_id)
            pf = self.storage.get_paper_portfolio(interaction.user.id)
            code = display_ticker(symbol)
            embed = discord.Embed(
                title=f"🟢 Simulasi Beli Berhasil — {code}",
                description=(
                    f"**Jumlah:** `{tx.lots:,} lot` ({tx.lots * 100:,} lembar){auto_note}\n"
                    f"**Harga:** {_fmt_price(tx.price)}\n"
                    f"**Fee Beli (0,15%):** Rp {tx.fee:,.0f}\n"
                    f"**Total Bayar:** Rp {tx.total:,.0f}\n"
                    f"**Sisa Saldo Virtual:** Rp {pf.cash:,.0f}"
                ),
                color=discord.Color.green(),
            )
            apply_stock_branding(embed, code, author_label=f"Paper Trading • {code}")
            embed.set_footer(text="Mode Simulasi (Paper Trading) — bukan transaksi uang asli.")
            await interaction.followup.send(embed=embed)
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="jual", description="Jual saham virtual pakai jumlah lot ATAU persentase kepemilikan")
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        lot="Jumlah lot yang ingin dijual (opsional jika memilih persen)",
        persen="Persentase lot yang ingin dijual (25%, 50%, 75%, atau 100%)",
        harga="Opsional: harga jual custom (kosongkan untuk pakai harga pasar terbaru)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def jual(
        self,
        interaction: discord.Interaction,
        kode_saham: str,
        lot: app_commands.Range[int, 1, 100000] | None = None,
        persen: Literal[25, 50, 75, 100] | None = None,
        harga: app_commands.Range[int, 1, 1000000] | None = None,
    ) -> None:
        if lot is None and persen is None:
            await interaction.response.send_message(
                "⚠️ Isi salah satu parameter: **`lot`** atau **`persen`** (mis. `persen: 100` untuk jual semua).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        try:
            symbol = normalize_idx_ticker(kode_saham)
            if harga is not None:
                exec_price = float(harga)
            else:
                prices = await asyncio.to_thread(fetch_latest_prices, [symbol])
                exec_price = prices.get(symbol, 0.0)
                if exec_price <= 0:
                    await interaction.followup.send(f"⚠️ Harga pasar untuk `{symbol}` tidak ditemukan.", ephemeral=True)
                    return

            auto_note = ""
            if lot is not None:
                final_lots = int(lot)
            else:
                pf_check = self.storage.get_paper_portfolio(interaction.user.id)
                owned = next((p.lots for p in pf_check.positions if p.symbol == symbol), 0)
                final_lots = calculate_sell_lots_from_pct(owned, int(persen))
                if final_lots <= 0:
                    await interaction.followup.send(
                        f"⚠️ Anda belum memiliki posisi **{display_ticker(symbol)}**.", ephemeral=True
                    )
                    return
                auto_note = f"\n*(Auto-hitung `{persen}%` dari `{owned:,} lot` → `{final_lots:,} lot`)*"

            tx = self.storage.paper_sell(interaction.user.id, symbol, final_lots, exec_price)
            self.storage.set_paper_notify_channel(interaction.user.id, interaction.channel_id)
            pf = self.storage.get_paper_portfolio(interaction.user.id)
            pnl = tx.realized_pnl or 0.0
            code = display_ticker(symbol)
            color = discord.Color.green() if pnl >= 0 else discord.Color.red()
            embed = discord.Embed(
                title=f"🔴 Simulasi Jual Berhasil — {code}",
                description=(
                    f"**Jumlah:** `{tx.lots:,} lot` ({tx.lots * 100:,} lembar){auto_note}\n"
                    f"**Harga:** {_fmt_price(tx.price)}\n"
                    f"**Fee Jual (0,25%):** Rp {tx.fee:,.0f}\n"
                    f"**Hasil Bersih:** Rp {tx.total:,.0f}\n"
                    f"**Profit/Loss Realisasi:** `Rp {pnl:+,.0f}`\n"
                    f"**Saldo Virtual:** Rp {pf.cash:,.0f}"
                ),
                color=color,
            )
            apply_stock_branding(embed, code, author_label=f"Paper Trading • {code}")
            embed.set_footer(text="Mode Simulasi (Paper Trading) — bukan transaksi uang asli.")
            await interaction.followup.send(embed=embed)
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="portofolio", description="Lihat saldo virtual, posisi terbuka, dan P&L simulasi Anda")
    async def portofolio(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        pf = self.storage.get_paper_portfolio(interaction.user.id)
        symbols = [p.symbol for p in pf.positions]
        latest_prices: dict[str, float] = {}
        if symbols:
            try:
                latest_prices = await asyncio.to_thread(fetch_latest_prices, symbols)
            except Exception:
                latest_prices = {}

        total_market_val = 0.0
        lines: list[str] = []
        for pos in pf.positions:
            cur_price = latest_prices.get(pos.symbol, pos.avg_price)
            market_val = pos.lots * 100 * cur_price
            cost_val = pos.lots * 100 * pos.avg_price
            pnl_rp = market_val - cost_val
            pnl_pct = (pnl_rp / cost_val * 100.0) if cost_val > 0 else 0.0
            total_market_val += market_val
            icon = "🟢" if pnl_rp >= 0 else "🔴"
            lines.append(
                f"{icon} **{display_ticker(pos.symbol)}** — `{pos.lots:,} lot` | "
                f"Avg {_fmt_price(pos.avg_price)} → {_fmt_price(cur_price)} | "
                f"`Rp {pnl_rp:+,.0f}` (`{pnl_pct:+.2f}%`)"
            )

        equity = pf.cash + total_market_val
        total_return_rp = equity - pf.initial_cash
        total_return_pct = (total_return_rp / pf.initial_cash * 100.0) if pf.initial_cash > 0 else 0.0
        color = discord.Color.green() if total_return_rp >= 0 else discord.Color.red()

        embed = discord.Embed(
            title=f"💼 Portofolio Simulasi — {interaction.user.display_name}",
            description=(
                f"**Modal Awal:** Rp {pf.initial_cash:,.0f}\n"
                f"**Kas Tersedia:** Rp {pf.cash:,.0f}\n"
                f"**Nilai Saham:** Rp {total_market_val:,.0f}\n"
                f"**Total Ekuitas:** Rp {equity:,.0f} (`Rp {total_return_rp:+,.0f}` / `{total_return_pct:+.2f}%`)"
            ),
            color=color,
        )
        embed.add_field(
            name="Posisi Terbuka",
            value="\n".join(lines) if lines else "Belum ada saham. Gunakan `/simulasi beli` untuk mulai latihan!",
            inline=False,
        )
        embed.set_footer(text="Mode Simulasi (Paper Trading) — gunakan /simulasi reset untuk mengulang modal.")
        pf_view = PortfolioActionView(
            storage=self.storage,
            user_id=interaction.user.id,
            display_name=interaction.user.display_name,
            build_eod_embed_fn=build_paper_eod_embed,
        )
        await interaction.followup.send(embed=embed, view=pf_view)

    @app_commands.command(
        name="limit_beli",
        description="Pasang limit order beli otomatis (pakai jumlah lot ATAU nominal modal)",
    )
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        harga_limit="Target harga beli maksimum (Rp)",
        lot="Jumlah lot (opsional jika mengisi modal)",
        modal="Nominal Rupiah (contoh: 500000 → auto hitung lot dari harga_limit)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def limit_beli(
        self,
        interaction: discord.Interaction,
        kode_saham: str,
        harga_limit: app_commands.Range[int, 1, 1000000],
        lot: app_commands.Range[int, 1, 100000] | None = None,
        modal: app_commands.Range[int, 10000, 100000000000] | None = None,
    ) -> None:
        if lot is None and modal is None:
            await interaction.response.send_message(
                "⚠️ Isi salah satu parameter: **`lot`** atau **`modal`** (contoh: `modal: 500000`).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        try:
            symbol = normalize_idx_ticker(kode_saham)
            prices = await asyncio.to_thread(fetch_latest_prices, [symbol])
            cur_price = prices.get(symbol)
            code = display_ticker(symbol)

            auto_note = ""
            if lot is not None:
                final_lots = int(lot)
            else:
                final_lots = calculate_lots_from_modal(float(modal), float(harga_limit))
                cost_1_lot = float(harga_limit) * 100 * 1.0015
                if final_lots <= 0:
                    await interaction.followup.send(
                        f"⚠️ Modal **Rp {modal:,.0f}** belum cukup untuk 1 lot **{code}** "
                        f"di harga limit {_fmt_price(float(harga_limit))} (butuh minimal **Rp {cost_1_lot:,.0f}**).",
                        ephemeral=True,
                    )
                    return
                auto_note = f"\n*(Auto-hitung dari modal Rp {modal:,.0f} → `{final_lots:,} lot`)*"

            channel_id = interaction.channel_id or 0
            order = self.storage.place_limit_order(
                user_id=interaction.user.id,
                channel_id=channel_id,
                symbol=symbol,
                side="BUY",
                lots=final_lots,
                limit_price=float(harga_limit),
            )
            cur_txt = _fmt_price(cur_price) if cur_price else "-"

            # Instant fill check if current real price already meets limit
            if cur_price is not None and cur_price <= order.limit_price:
                outcomes = self.storage.match_limit_orders({symbol: cur_price})
                if outcomes and outcomes[0][1] is not None:
                    tx = outcomes[0][1]
                    embed = discord.Embed(
                        title=f"🟢 Limit Order #{order.id} Langsung Terisi — BUY {code}",
                        description=(
                            f"Harga pasar ({cur_txt}) sudah ≤ limit ({_fmt_price(order.limit_price)}).\n"
                            f"**Jumlah:** `{tx.lots:,} lot` @ **{_fmt_price(tx.price)}**{auto_note}\n"
                            f"**Fee Beli (0,15%):** Rp {tx.fee:,.0f} | **Total:** Rp {tx.total:,.0f}"
                        ),
                        color=discord.Color.green(),
                    )
                    apply_stock_branding(embed, code, author_label=f"Simulasi Limit Order • {code}")
                    await interaction.followup.send(embed=embed)
                    return

            embed = discord.Embed(
                title=f"⏳ Limit Order #{order.id} Aktif — BUY {code}",
                description=(
                    f"**Jumlah:** `{order.lots:,} lot` ({order.lots * 100:,} lembar){auto_note}\n"
                    f"**Harga Limit:** **{_fmt_price(order.limit_price)}** (Harga pasar: {cur_txt})\n"
                    f"Order akan tereksekusi otomatis saat harga pasar asli **≤ {_fmt_price(order.limit_price)}**."
                ),
                color=discord.Color.gold(),
            )
            apply_stock_branding(embed, code, author_label=f"Simulasi Limit Order • {code}")
            embed.set_footer(text="Dicek otomatis tiap 5 menit • Gunakan /simulasi batal untuk membatalkan.")
            await interaction.followup.send(embed=embed)
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(
        name="limit_jual",
        description="Pasang limit order jual otomatis (pakai jumlah lot ATAU persentase kepemilikan)",
    )
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        harga_limit="Target harga jual minimum (Rp)",
        lot="Jumlah lot (opsional jika memilih persen)",
        persen="Persentase lot yang ingin dijual (25%, 50%, 75%, atau 100%)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def limit_jual(
        self,
        interaction: discord.Interaction,
        kode_saham: str,
        harga_limit: app_commands.Range[int, 1, 1000000],
        lot: app_commands.Range[int, 1, 100000] | None = None,
        persen: Literal[25, 50, 75, 100] | None = None,
    ) -> None:
        if lot is None and persen is None:
            await interaction.response.send_message(
                "⚠️ Isi salah satu parameter: **`lot`** atau **`persen`** (mis. `persen: 100` untuk jual semua).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        try:
            symbol = normalize_idx_ticker(kode_saham)
            prices = await asyncio.to_thread(fetch_latest_prices, [symbol])
            cur_price = prices.get(symbol)
            code = display_ticker(symbol)

            auto_note = ""
            if lot is not None:
                final_lots = int(lot)
            else:
                pf_check = self.storage.get_paper_portfolio(interaction.user.id)
                owned = next((p.lots for p in pf_check.positions if p.symbol == symbol), 0)
                final_lots = calculate_sell_lots_from_pct(owned, int(persen))
                if final_lots <= 0:
                    await interaction.followup.send(
                        f"⚠️ Anda belum memiliki posisi **{code}**.", ephemeral=True
                    )
                    return
                auto_note = f"\n*(Auto-hitung `{persen}%` dari `{owned:,} lot` → `{final_lots:,} lot`)*"

            channel_id = interaction.channel_id or 0
            order = self.storage.place_limit_order(
                user_id=interaction.user.id,
                channel_id=channel_id,
                symbol=symbol,
                side="SELL",
                lots=final_lots,
                limit_price=float(harga_limit),
            )
            cur_txt = _fmt_price(cur_price) if cur_price else "-"

            if cur_price is not None and cur_price >= order.limit_price:
                outcomes = self.storage.match_limit_orders({symbol: cur_price})
                if outcomes and outcomes[0][1] is not None:
                    tx = outcomes[0][1]
                    pnl = tx.realized_pnl or 0.0
                    embed = discord.Embed(
                        title=f"🔴 Limit Order #{order.id} Langsung Terisi — SELL {code}",
                        description=(
                            f"Harga pasar ({cur_txt}) sudah ≥ limit ({_fmt_price(order.limit_price)}).\n"
                            f"**Jumlah:** `{tx.lots:,} lot` @ **{_fmt_price(tx.price)}**{auto_note}\n"
                            f"**Fee Jual (0,25%):** Rp {tx.fee:,.0f} | **P&L:** `Rp {pnl:+,.0f}`"
                        ),
                        color=discord.Color.green() if pnl >= 0 else discord.Color.red(),
                    )
                    apply_stock_branding(embed, code, author_label=f"Simulasi Limit Order • {code}")
                    await interaction.followup.send(embed=embed)
                    return

            embed = discord.Embed(
                title=f"⏳ Limit Order #{order.id} Aktif — SELL {code}",
                description=(
                    f"**Jumlah:** `{order.lots:,} lot` ({order.lots * 100:,} lembar){auto_note}\n"
                    f"**Harga Limit:** **{_fmt_price(order.limit_price)}** (Harga pasar: {cur_txt})\n"
                    f"Order akan tereksekusi otomatis saat harga pasar asli **≥ {_fmt_price(order.limit_price)}**."
                ),
                color=discord.Color.gold(),
            )
            apply_stock_branding(embed, code, author_label=f"Simulasi Limit Order • {code}")
            embed.set_footer(text="Dicek otomatis tiap 5 menit • Gunakan /simulasi batal untuk membatalkan.")
            await interaction.followup.send(embed=embed)
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="order", description="Lihat daftar limit order simulasi Anda")
    @app_commands.describe(status="Filter status order: OPEN, FILLED, CANCELLED, atau SEMUA")
    async def order(
        self,
        interaction: discord.Interaction,
        status: Literal["OPEN", "FILLED", "CANCELLED", "SEMUA"] = "OPEN",
    ) -> None:
        query_status = None if status == "SEMUA" else status
        orders = self.storage.get_user_orders(interaction.user.id, status=query_status, limit=15)
        if not orders:
            await interaction.response.send_message(
                f"ℹ️ Tidak ada limit order dengan status `{status}`.", ephemeral=True
            )
            return

        lines: list[str] = []
        for o in orders:
            icon = "⏳" if o.status == "OPEN" else ("✅" if o.status == "FILLED" else "🚫")
            fill_txt = f" → filled @ {_fmt_price(o.filled_price)}" if o.filled_price is not None else ""
            lines.append(
                f"{icon} **#{o.id} {o.side} {display_ticker(o.symbol)}** "
                f"`{o.lots:,} lot` @ {_fmt_price(o.limit_price)}{fill_txt} (`{o.status}`)"
            )
        embed = discord.Embed(
            title=f"📋 Limit Order Simulasi ({status}) — {interaction.user.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="batal", description="Batalkan limit order simulasi yang masih OPEN")
    @app_commands.describe(order_id="ID order yang ingin dibatalkan (lihat di /simulasi order)")
    async def batal(self, interaction: discord.Interaction, order_id: int) -> None:
        cancelled = self.storage.cancel_limit_order(order_id, interaction.user.id)
        if cancelled:
            await interaction.response.send_message(f"🚫 Limit order **#{order_id}** berhasil dibatalkan.", ephemeral=True)
        else:
            await interaction.response.send_message(
                f"⚠️ Limit order **#{order_id}** tidak ditemukan atau sudah tidak berstatus `OPEN`.", ephemeral=True
            )

    @app_commands.command(
        name="ringkasan",
        description="Lihat ringkasan akhir pasar (EOD) portofolio simulasi Anda sekarang",
    )
    async def ringkasan(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        self.storage.set_paper_notify_channel(interaction.user.id, interaction.channel_id)
        pf = self.storage.get_paper_portfolio(interaction.user.id)
        symbols = [p.symbol for p in pf.positions]
        latest_prices: dict[str, float] = {}
        if symbols:
            try:
                latest_prices = await asyncio.to_thread(fetch_latest_prices, symbols)
            except Exception:
                latest_prices = {}

        date_str = datetime.now(JAKARTA_TZ).strftime("%Y-%m-%d")
        embed = build_paper_eod_embed(
            storage=self.storage,
            user_id=interaction.user.id,
            display_name=interaction.user.display_name,
            latest_prices=latest_prices,
            date_str=date_str,
            title_prefix="📊 Ringkasan Akhir Pasar (Simulasi)",
            save_snapshot=False,
        )
        pf_view = PortfolioActionView(
            storage=self.storage,
            user_id=interaction.user.id,
            display_name=interaction.user.display_name,
            build_eod_embed_fn=build_paper_eod_embed,
        )
        await interaction.followup.send(embed=embed, view=pf_view)

    @app_commands.command(name="riwayat", description="Lihat riwayat transaksi simulasi terakhir Anda")
    async def riwayat(self, interaction: discord.Interaction) -> None:
        txs = self.storage.get_paper_transactions(interaction.user.id, limit=10)
        if not txs:
            await interaction.response.send_message(
                "ℹ️ Belum ada riwayat transaksi simulasi.", ephemeral=True
            )
            return

        lines: list[str] = []
        for tx in txs:
            icon = "🟢" if tx.side == "BUY" else "🔴"
            pnl_txt = f" | P&L `Rp {tx.realized_pnl:+,.0f}`" if tx.realized_pnl is not None else ""
            lines.append(
                f"{icon} **{tx.side} {display_ticker(tx.symbol)}** `{tx.lots:,} lot` @ {_fmt_price(tx.price)}{pnl_txt}"
            )
        embed = discord.Embed(
            title=f"🧾 Riwayat Simulasi — {interaction.user.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="reset", description="Reset akun simulasi dengan modal virtual baru")
    @app_commands.describe(modal="Modal awal virtual dalam Rupiah (default: 100.000.000)")
    async def reset(
        self,
        interaction: discord.Interaction,
        modal: app_commands.Range[int, 100000, 100000000000] = int(DEFAULT_PAPER_CASH),
    ) -> None:
        self.storage.reset_paper_account(interaction.user.id, float(modal))
        await interaction.response.send_message(
            f"🔄 Akun simulasi di-reset dengan modal virtual **Rp {modal:,.0f}**.",
            ephemeral=True,
        )


class JurnalGroup(app_commands.Group):
    """Slash command group for personal trading journal & performance tracking."""

    def __init__(self, storage: BotStorage) -> None:
        super().__init__(name="jurnal", description="Catat & evaluasi hasil trading Anda secara disiplin")
        self.storage = storage

    @app_commands.command(name="catat", description="Catat transaksi yang sudah selesai ke jurnal trading")
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        harga_beli="Harga beli rata-rata (Rp)",
        harga_jual="Harga jual rata-rata (Rp)",
        lot="Jumlah lot",
        alasan="Catatan singkat alasan entry/exit atau evaluasi",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def catat(
        self,
        interaction: discord.Interaction,
        kode_saham: str,
        harga_beli: app_commands.Range[int, 1, 1000000],
        harga_jual: app_commands.Range[int, 1, 1000000],
        lot: app_commands.Range[int, 1, 100000],
        alasan: str = "",
    ) -> None:
        try:
            symbol = normalize_idx_ticker(kode_saham)
            entry = self.storage.add_journal_entry(
                user_id=interaction.user.id,
                symbol=symbol,
                entry_price=float(harga_beli),
                exit_price=float(harga_jual),
                lots=int(lot),
                reason=alasan,
            )
            icon = "🟢" if entry.pnl_rp >= 0 else "🔴"
            await interaction.response.send_message(
                f"{icon} Jurnal **#{entry.id}** tersimpan: **{display_ticker(symbol)}** "
                f"`{entry.lots:,} lot` ({_fmt_price(entry.entry_price)} → {_fmt_price(entry.exit_price)}) | "
                f"Net P&L: `Rp {entry.pnl_rp:+,.0f}` (`{entry.pnl_pct:+.2f}%`)",
                ephemeral=True,
            )
        except (StockDataError, ValueError) as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="daftar", description="Lihat 10 catatan jurnal trading terakhir Anda")
    async def daftar(self, interaction: discord.Interaction) -> None:
        entries = self.storage.get_journal_entries(interaction.user.id, limit=10)
        if not entries:
            await interaction.response.send_message(
                "ℹ️ Jurnal Anda masih kosong. Gunakan `/jurnal catat` untuk mulai mencatat.",
                ephemeral=True,
            )
            return

        lines: list[str] = []
        for e in entries:
            icon = "🟢" if e.pnl_rp >= 0 else "🔴"
            note = f" — *{e.reason}*" if e.reason else ""
            lines.append(
                f"{icon} **#{e.id} {display_ticker(e.symbol)}** `{e.lots:,} lot` | "
                f"{_fmt_price(e.entry_price)} → {_fmt_price(e.exit_price)} | "
                f"`{e.pnl_pct:+.2f}%` (`Rp {e.pnl_rp:+,.0f}`){note}"
            )
        embed = discord.Embed(
            title=f"📓 Jurnal Trading — {interaction.user.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Perhitungan P&L sudah memperhitungkan fee default beli 0,15% & jual 0,25%.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="statistik", description="Lihat statistik win rate & rata-rata P&L dari jurnal Anda")
    async def statistik(self, interaction: discord.Interaction) -> None:
        stats = self.storage.get_journal_stats(interaction.user.id)
        if stats.total_trades == 0:
            await interaction.response.send_message(
                "ℹ️ Belum ada data jurnal untuk dihitung.", ephemeral=True
            )
            return

        color = discord.Color.green() if stats.total_pnl_rp >= 0 else discord.Color.red()
        embed = discord.Embed(
            title=f"📊 Statistik Jurnal — {interaction.user.display_name}",
            description=(
                f"**Total Transaksi:** {stats.total_trades} "
                f"(✅ {stats.winning_trades} profit | ❌ {stats.losing_trades} rugi | ➖ {stats.breakeven_trades} impas)\n"
                f"**Win Rate:** `{stats.win_rate_pct:.1f}%`\n"
                f"**Total P&L Bersih:** `Rp {stats.total_pnl_rp:+,.0f}`\n"
                f"**Rata-rata Return/Trade:** `{stats.avg_pnl_pct:+.2f}%`\n"
                f"**Terbaik / Terburuk:** `{stats.best_pnl_pct:+.2f}%` / `{stats.worst_pnl_pct:+.2f}%`"
            ),
            color=color,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hapus", description="Hapus catatan jurnal berdasarkan ID")
    @app_commands.describe(entry_id="ID jurnal yang ingin dihapus (lihat di /jurnal daftar)")
    async def hapus(self, interaction: discord.Interaction, entry_id: int) -> None:
        deleted = self.storage.delete_journal_entry(entry_id, interaction.user.id)
        if deleted:
            await interaction.response.send_message(f"🗑️ Catatan jurnal **#{entry_id}** dihapus.", ephemeral=True)
        else:
            await interaction.response.send_message(f"⚠️ Catatan jurnal **#{entry_id}** tidak ditemukan.", ephemeral=True)


class WatchlistGroup(app_commands.Group):
    """Slash command group for managing personal IDX stock watchlist."""

    def __init__(self, storage: BotStorage) -> None:
        super().__init__(name="watchlist", description="Kelola daftar saham pantauan (watchlist) Anda")
        self.storage = storage

    @app_commands.command(name="tambah", description="Tambahkan saham ke watchlist Anda")
    @app_commands.describe(kode_saham="Kode saham BEI, contoh: BBCA")
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def tambah(self, interaction: discord.Interaction, kode_saham: str) -> None:
        try:
            symbol = normalize_idx_ticker(kode_saham)
            added = self.storage.add_watchlist(interaction.user.id, symbol)
            code = display_ticker(symbol)
            if added:
                await interaction.response.send_message(f"✅ **{code}** ditambahkan ke watchlist Anda.", ephemeral=True)
            else:
                await interaction.response.send_message(f"ℹ️ **{code}** sudah ada di watchlist Anda.", ephemeral=True)
        except StockDataError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="hapus", description="Hapus saham dari watchlist Anda")
    @app_commands.describe(kode_saham="Kode saham BEI, contoh: BBCA")
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def hapus(self, interaction: discord.Interaction, kode_saham: str) -> None:
        try:
            symbol = normalize_idx_ticker(kode_saham)
            removed = self.storage.remove_watchlist(interaction.user.id, symbol)
            code = display_ticker(symbol)
            if removed:
                await interaction.response.send_message(f"🗑️ **{code}** dihapus dari watchlist Anda.", ephemeral=True)
            else:
                await interaction.response.send_message(f"ℹ️ **{code}** tidak ditemukan di watchlist Anda.", ephemeral=True)
        except StockDataError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="cek", description="Analisis seluruh saham dalam watchlist Anda")
    async def cek(self, interaction: discord.Interaction) -> None:
        symbols = self.storage.get_watchlist(interaction.user.id)
        if not symbols:
            await interaction.response.send_message(
                "ℹ️ Watchlist Anda masih kosong. Gunakan `/watchlist tambah <kode_saham>`.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        results = await asyncio.gather(
            *(asyncio.to_thread(analyze_stock, sym, "6mo") for sym in symbols),
            return_exceptions=True,
        )
        lines: list[str] = []
        for sym, res in zip(symbols, results):
            code = display_ticker(sym)
            if isinstance(res, Exception):
                lines.append(f"• **{code}**: Gagal memuat data")
            else:
                _, badge = _rec_style(res.recommendation)
                sign = "+" if res.change_pct >= 0 else ""
                lines.append(
                    f"{badge} **{res.display_symbol}** — {_fmt_price(res.last_price)} "
                    f"({sign}{res.change_pct:.2f}%) | `{res.ma_cross_status}` | **{res.recommendation}**"
                )

        embed = discord.Embed(
            title=f"📋 Watchlist Saham {interaction.user.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=DISCLAIMER_TEXT)
        await interaction.followup.send(embed=embed)


def create_bot(settings: Settings) -> IDXStockBot:
    """Create and configure bot instance with all slash commands."""
    bot = IDXStockBot(settings)
    bot.tree.add_command(WatchlistGroup(bot.storage))
    bot.tree.add_command(SimulasiGroup(bot.storage))
    bot.tree.add_command(JurnalGroup(bot.storage))

    @bot.tree.command(name="analisis", description="Analisis saham Indonesia (BEI/IDX) & rekomendasi BUY/SELL/HOLD")
    @app_commands.describe(
        kode_saham="Kode saham BEI, contoh: BBCA, BBRI, TLKM, ASII, atau IHSG",
        periode="Rentang data historis (default: 6mo)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def analisis_cmd(
        interaction: discord.Interaction,
        kode_saham: str,
        periode: Literal["3mo", "6mo", "1y"] = "6mo",
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            analysis, tv = await asyncio.gather(
                asyncio.to_thread(analyze_stock, kode_saham, periode),
                asyncio.to_thread(fetch_tradingview_consensus, kode_saham),
            )
            embed = build_analysis_embed(analysis, tv=tv)
            action_view = StockActionView(
                storage=bot.storage,
                symbol=analysis.symbol,
                build_analysis_embed_fn=build_analysis_embed,
                period=periode,
            )
            chart_buf = await asyncio.to_thread(generate_analysis_chart, analysis)
            if chart_buf is not None:
                file = discord.File(chart_buf, filename=f"{analysis.display_symbol}_chart.png")
                embed.set_image(url=f"attachment://{analysis.display_symbol}_chart.png")
                await interaction.followup.send(embed=embed, file=file, view=action_view)
            else:
                await interaction.followup.send(embed=embed, view=action_view)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            logger.exception("Error saat menjalankan /analisis %s", kode_saham)
            await interaction.followup.send(
                f"❌ Terjadi kesalahan saat menganalisis `{kode_saham}`: {exc}",
                ephemeral=True,
            )

    @bot.tree.command(name="ihsg", description="Ringkasan kondisi IHSG dan saham unggulan BEI")
    async def ihsg_cmd(interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        try:
            tickers = ["IHSG", "BBCA", "BBRI", "BMRI", "TLKM", "ASII"]
            macro_task = asyncio.to_thread(fetch_macro_context)
            tv_task = asyncio.to_thread(fetch_tradingview_consensus, "IHSG")
            results = await asyncio.gather(
                *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
                return_exceptions=True,
            )
            macro, tv_ihsg = await asyncio.gather(macro_task, tv_task)

            ihsg_res = results[0]
            if isinstance(ihsg_res, Exception):
                await interaction.followup.send(f"⚠️ Gagal mengambil data IHSG: {ihsg_res}")
                return

            embed = build_analysis_embed(ihsg_res, tv=tv_ihsg)
            summary_lines: list[str] = []
            for ticker, res in zip(tickers[1:], results[1:]):
                if isinstance(res, Exception):
                    summary_lines.append(f"• **{ticker}**: Gagal memuat data")
                else:
                    _, badge = _rec_style(res.recommendation)
                    sign = "+" if res.change_pct >= 0 else ""
                    summary_lines.append(
                        f"{badge} **{res.display_symbol}** — {_fmt_price(res.last_price)} "
                        f"({sign}{res.change_pct:.2f}%) | `{res.recommendation}`"
                    )

            embed.add_field(
                name="Pantauan Saham Blue Chip",
                value="\n".join(summary_lines) or "-",
                inline=False,
            )
            if macro.quotes:
                tone_icon = "🟢" if macro.risk_tone == "RISK-ON" else ("🔴" if macro.risk_tone == "RISK-OFF" else "🟡")
                embed.add_field(
                    name=f"{tone_icon} Konteks Global ({macro.risk_tone})",
                    value=f"{macro.note}\n{format_macro_lines(macro)}",
                    inline=False,
                )
            ihsg_view = StockActionView(
                storage=bot.storage,
                symbol="IHSG",
                build_analysis_embed_fn=build_analysis_embed,
                period="6mo",
            )
            await interaction.followup.send(embed=embed, view=ihsg_view)
        except Exception as exc:
            logger.exception("Error saat menjalankan /ihsg")
            await interaction.followup.send(f"❌ Terjadi kesalahan: {exc}", ephemeral=True)

    @bot.tree.command(name="screener", description="Scan sinyal BUY/SELL/HOLD untuk daftar saham populer BEI")
    @app_commands.describe(
        kategori="Pilih kategori sektor/indeks saham BEI",
        filter_sinyal="Filter tambahan untuk hasil screener",
    )
    async def screener_cmd(
        interaction: discord.Interaction,
        kategori: Literal["bluechip", "perbankan", "energi", "telko_tech", "konsumer"] = "bluechip",
        filter_sinyal: Literal["semua", "buy_only", "sell_only", "oversold", "volume_tinggi"] = "semua",
    ) -> None:
        await interaction.response.defer(thinking=True)
        tickers = IDX_CATEGORIES.get(kategori, IDX_CATEGORIES["bluechip"])
        results = await asyncio.gather(
            *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
            return_exceptions=True,
        )

        valid: list[StockAnalysis] = [r for r in results if isinstance(r, StockAnalysis)]
        valid = apply_screener_filter(valid, filter_sinyal)
        valid.sort(key=lambda x: x.score, reverse=True)

        lines: list[str] = []
        for item in valid:
            _, badge = _rec_style(item.recommendation)
            sign = "+" if item.change_pct >= 0 else ""
            rsi = f"{item.rsi_14:.0f}" if item.rsi_14 is not None else "-"
            lines.append(
                f"{badge} **{item.display_symbol:<5}** | {_fmt_price(item.last_price)} "
                f"({sign}{item.change_pct:.2f}%) | RSI `{rsi}` | **{item.recommendation}** (`{item.score:+d}`)"
            )

        embed = discord.Embed(
            title=f"📊 Screener Saham BEI — {kategori.upper()} ({filter_sinyal})",
            description="\n".join(lines) if lines else "Tidak ada saham yang memenuhi kriteria filter.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=DISCLAIMER_TEXT)
        await interaction.followup.send(embed=embed)

    @bot.tree.command(
        name="bsjp",
        description="Screener BSJP (Beli Sore Jual Pagi) — cari saham momentum penutupan untuk swing semalam",
    )
    @app_commands.describe(
        kategori="Kategori saham BEI yang dipindai (default: semua)",
        harga_min="Opsional: filter harga minimum (Rp)",
        harga_max="Opsional: filter harga maksimum (Rp)",
        skor_min="Skor minimum BSJP dari 10 (default: 5)",
        tampilkan_chart="Tampilkan grafik teknikal kandidat teratas (default: True)",
    )
    async def bsjp_cmd(
        interaction: discord.Interaction,
        kategori: Literal["semua", "bluechip", "perbankan", "energi", "telko_tech", "konsumer"] = "semua",
        harga_min: app_commands.Range[int, 1, 1000000] | None = None,
        harga_max: app_commands.Range[int, 1, 1000000] | None = None,
        skor_min: Literal[4, 5, 6, 7] = 5,
        tampilkan_chart: bool = True,
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            symbols = IDX_CATEGORIES.get(kategori) if kategori != "semua" else None
            (candidates, total_scanned), macro = await asyncio.gather(
                asyncio.to_thread(
                    screen_bsjp,
                    symbols,
                    float(harga_min) if harga_min is not None else None,
                    float(harga_max) if harga_max is not None else None,
                    skor_min,
                    8,
                    "3mo",
                ),
                asyncio.to_thread(fetch_macro_context),
            )
            embed = build_bsjp_embed(
                candidates=candidates,
                kategori=kategori,
                min_score=skor_min,
                total_scanned=total_scanned,
                macro=macro,
            )

            bsjp_view = (
                BSJPActionView(bot.storage, candidates[0].display_symbol, build_analysis_embed)
                if candidates
                else None
            )
            if tampilkan_chart and candidates and candidates[0].analysis is not None:
                top_analysis = candidates[0].analysis
                chart_buf = await asyncio.to_thread(generate_analysis_chart, top_analysis)
                if chart_buf is not None:
                    filename = f"{top_analysis.display_symbol}_bsjp.png"
                    file = discord.File(chart_buf, filename=filename)
                    embed.set_image(url=f"attachment://{filename}")
                    await interaction.followup.send(embed=embed, file=file, view=bsjp_view)
                    return

            await interaction.followup.send(embed=embed, view=bsjp_view)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            logger.exception("Error saat menjalankan /bsjp")
            await interaction.followup.send(f"❌ Terjadi kesalahan saat memindai BSJP: {exc}", ephemeral=True)

    @bot.tree.command(name="bandingkan", description="Bandingkan dua saham Indonesia secara berdampingan")
    @app_commands.describe(
        saham1="Kode saham pertama (contoh: BBCA)",
        saham2="Kode saham kedua (contoh: BBRI)",
    )
    @app_commands.autocomplete(saham1=ticker_autocomplete, saham2=ticker_autocomplete)
    async def bandingkan_cmd(
        interaction: discord.Interaction,
        saham1: str,
        saham2: str,
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            a1, a2 = await asyncio.gather(
                asyncio.to_thread(analyze_stock, saham1, "6mo"),
                asyncio.to_thread(analyze_stock, saham2, "6mo"),
            )
            embed = discord.Embed(
                title=f"⚖️ Perbandingan {a1.display_symbol} vs {a2.display_symbol}",
                color=discord.Color.blurple(),
            )
            for item in (a1, a2):
                _, badge = _rec_style(item.recommendation)
                sign = "+" if item.change_pct >= 0 else ""
                rsi = f"{item.rsi_14:.1f}" if item.rsi_14 is not None else "-"
                pe = f"{item.pe_ratio:.2f}x" if item.pe_ratio is not None else "-"
                pb = f"{item.pb_ratio:.2f}x" if item.pb_ratio is not None else "-"
                embed.add_field(
                    name=f"{badge} {item.display_symbol} ({item.recommendation})",
                    value=(
                        f"**Harga:** {_fmt_price(item.last_price)} ({sign}{item.change_pct:.2f}%)\n"
                        f"**Skor:** `{item.score:+d}/{item.max_score}` ({item.confidence_pct}%)\n"
                        f"**MA Cross:** {item.ma_cross_status}\n"
                        f"**RSI (14):** {rsi} | **OBV:** {item.obv_trend}\n"
                        f"**PER / PBV:** {pe} / {pb}\n"
                        f"**Target / SL:** {_fmt_price(item.target_price)} / {_fmt_price(item.stop_loss)}"
                    ),
                    inline=True,
                )
            embed.set_footer(text=DISCLAIMER_TEXT)
            await interaction.followup.send(embed=embed)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            logger.exception("Error saat menjalankan /bandingkan")
            await interaction.followup.send(f"❌ Terjadi kesalahan: {exc}", ephemeral=True)

    @bot.tree.command(
        name="cari_harga",
        description="Cari saham BEI di rentang harga (misal 100 s/d 200) beserta analisisnya",
    )
    @app_commands.describe(
        harga_min="Harga minimum dalam Rupiah (contoh: 100)",
        harga_max="Harga maksimum dalam Rupiah (contoh: 200)",
        periode="Rentang data historis untuk analisis (default: 6mo)",
        filter_sinyal="Filter tambahan untuk hasil pencarian",
    )
    async def cari_harga_cmd(
        interaction: discord.Interaction,
        harga_min: app_commands.Range[int, 1, 1000000],
        harga_max: app_commands.Range[int, 1, 1000000],
        periode: Literal["3mo", "6mo", "1y"] = "6mo",
        filter_sinyal: Literal["semua", "buy_only", "sell_only", "oversold", "volume_tinggi"] = "semua",
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            results, total_matched = await asyncio.to_thread(
                find_stocks_in_price_range,
                float(harga_min),
                float(harga_max),
                periode,
                10,
                filter_sinyal,
            )

            if not results:
                await interaction.followup.send(
                    f"ℹ️ Tidak ditemukan saham BEI di rentang harga "
                    f"**Rp {harga_min:,} – Rp {harga_max:,}** dengan filter `{filter_sinyal}`."
                )
                return

            lines: list[str] = []
            for item in results:
                _, badge = _rec_style(item.recommendation)
                sign = "+" if item.change_pct >= 0 else ""
                rsi = f"{item.rsi_14:.0f}" if item.rsi_14 is not None else "-"
                lines.append(
                    f"{badge} **{item.display_symbol}** — {_fmt_price(item.last_price)} "
                    f"({sign}{item.change_pct:.2f}%) | RSI `{rsi}` | "
                    f"**{item.recommendation}** (`{item.score:+d}`) | "
                    f"TP {_fmt_price(item.target_price)} / SL {_fmt_price(item.stop_loss)}"
                )

            note_limit = (
                f"\n\n*Menampilkan maks. 10 dari {total_matched} saham yang cocok di rentang harga.*"
                if total_matched > len(results)
                else ""
            )

            summary_embed = discord.Embed(
                title=f"🔍 Saham BEI Rp {harga_min:,} – Rp {harga_max:,} ({filter_sinyal})",
                description="\n".join(lines) + note_limit,
                color=discord.Color.blurple(),
            )
            summary_embed.set_footer(text=DISCLAIMER_TEXT)

            top_pick = results[0]
            apply_stock_branding(summary_embed, top_pick.display_symbol, author_label=f"Pencarian Harga • Top: {top_pick.display_symbol}")
            top_embed = build_analysis_embed(top_pick)
            top_embed.title = f"⭐ Kandidat Teratas: {top_embed.title}"

            top_view = StockActionView(
                storage=bot.storage,
                symbol=top_pick.symbol,
                build_analysis_embed_fn=build_analysis_embed,
                period=periode,
            )
            chart_buf = await asyncio.to_thread(generate_analysis_chart, top_pick)
            if chart_buf is not None:
                file = discord.File(chart_buf, filename=f"{top_pick.display_symbol}_chart.png")
                top_embed.set_image(url=f"attachment://{top_pick.display_symbol}_chart.png")
                await interaction.followup.send(embeds=[summary_embed, top_embed], file=file, view=top_view)
            else:
                await interaction.followup.send(embeds=[summary_embed, top_embed], view=top_view)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            logger.exception("Error saat menjalankan /cari_harga %s-%s", harga_min, harga_max)
            await interaction.followup.send(f"❌ Terjadi kesalahan: {exc}", ephemeral=True)

    @bot.tree.command(
        name="kalkulator_lot",
        description="Hitung jumlah lot maksimal BEI (1 lot = 100 lembar) sesuai modal & manajemen risiko",
    )
    @app_commands.describe(
        modal="Total modal dalam Rupiah (contoh: 10000000)",
        risiko_persen="Batas risiko per transaksi dalam % (contoh: 2)",
        kode_saham="Kode saham BEI (contoh: BBCA)",
        harga_beli="Opsional: harga beli custom (kosongkan untuk pakai harga terakhir)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def kalkulator_lot_cmd(
        interaction: discord.Interaction,
        modal: app_commands.Range[int, 100000, 100000000000],
        risiko_persen: app_commands.Range[float, 0.1, 50.0],
        kode_saham: str,
        harga_beli: app_commands.Range[int, 1, 1000000] | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            analysis = await asyncio.to_thread(analyze_stock, kode_saham, "6mo")
            plan = calculate_lot_plan(
                analysis=analysis,
                modal=float(modal),
                risk_pct=float(risiko_persen),
                entry_override=float(harga_beli) if harga_beli else None,
            )
            embed = discord.Embed(
                title=f"🧮 Kalkulator Lot BEI — {plan.display_symbol}",
                color=discord.Color.teal(),
            )
            apply_stock_branding(embed, plan.display_symbol, author_label=f"Manajemen Risiko • {plan.display_symbol}")
            embed.add_field(
                name="Parameter Risiko",
                value=(
                    f"**Modal:** Rp {plan.modal:,.0f}\n"
                    f"**Risiko Maks ({plan.risk_pct:.1f}%):** Rp {plan.max_risk_rp:,.0f}\n"
                    f"**Entry / SL / TP:** {_fmt_price(plan.entry_price)} / "
                    f"{_fmt_price(plan.stop_loss)} / {_fmt_price(plan.target_price)}"
                ),
                inline=False,
            )
            embed.add_field(
                name="Rekomendasi Ukuran Posisi",
                value=(
                    f"**Maksimal Beli:** `{plan.max_lots:,} lot` ({plan.total_shares:,} lembar)\n"
                    f"**Nilai Posisi:** Rp {plan.position_value:,.0f}\n"
                    f"**Potensi Profit (TP):** Rp {plan.potential_profit:,.0f} "
                    f"(R:R `1 : {plan.risk_reward_ratio:.2f}`)"
                ),
                inline=False,
            )
            embed.set_footer(text="Harga disesuaikan dengan fraksi (tick size) resmi BEI. " + DISCLAIMER_TEXT)
            await interaction.followup.send(embed=embed)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(
        name="backtest",
        description="Uji performa historis strategi MA Cross 9/26 + RSI pada saham BEI",
    )
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        periode="Rentang data historis backtest (default: 2y)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def backtest_cmd(
        interaction: discord.Interaction,
        kode_saham: str,
        periode: Literal["1y", "2y", "5y"] = "2y",
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            res = await asyncio.to_thread(backtest_stock, kode_saham, periode)
            color = discord.Color.green() if res.strategy_return_pct >= 0 else discord.Color.red()
            embed = discord.Embed(
                title=f"📈 Backtest MA Cross 9/26 + RSI — {res.display_symbol} ({res.period})",
                description=f"Diuji pada `{res.total_bars}` hari perdagangan terakhir.",
                color=color,
            )
            apply_stock_branding(embed, res.display_symbol, author_label=f"Backtest • {res.display_symbol}")
            embed.add_field(
                name="Statistik Performa",
                value=(
                    f"**Total Transaksi:** {res.total_trades} ({res.winning_trades} profit)\n"
                    f"**Win Rate:** `{res.win_rate_pct:.1f}%`\n"
                    f"**Return Strategi:** `{res.strategy_return_pct:+.2f}%`\n"
                    f"**Buy & Hold Return:** `{res.buy_hold_return_pct:+.2f}%`\n"
                    f"**Max Drawdown:** `-{res.max_drawdown_pct:.2f}%`"
                ),
                inline=False,
            )
            embed.set_footer(text=DISCLAIMER_TEXT)
            bt_view = StockActionView(
                storage=bot.storage,
                symbol=res.symbol,
                build_analysis_embed_fn=build_analysis_embed,
                period="6mo",
            )
            await interaction.followup.send(embed=embed, view=bt_view)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(name="alert_tambah", description="Pasang notifikasi harga otomatis untuk saham BEI")
    @app_commands.describe(
        kode_saham="Kode saham BEI (contoh: BBCA)",
        harga_target="Harga target dalam Rupiah",
        kondisi="Kondisi pemicu: otomatis, above (naik >= target), atau below (turun <= target)",
    )
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def alert_tambah_cmd(
        interaction: discord.Interaction,
        kode_saham: str,
        harga_target: app_commands.Range[int, 1, 1000000],
        kondisi: Literal["otomatis", "above", "below"] = "otomatis",
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            symbol = normalize_idx_ticker(kode_saham)
            prices = await asyncio.to_thread(fetch_latest_prices, [symbol])
            current_price = prices.get(symbol)
            if current_price is None:
                await interaction.followup.send(f"⚠️ Harga saat ini untuk `{symbol}` tidak ditemukan.", ephemeral=True)
                return

            resolved_cond = kondisi
            if resolved_cond == "otomatis":
                resolved_cond = "above" if float(harga_target) >= current_price else "below"

            channel_id = interaction.channel_id or 0
            alert_id = bot.storage.add_alert(
                user_id=interaction.user.id,
                channel_id=channel_id,
                symbol=symbol,
                target_price=float(harga_target),
                condition=resolved_cond,
            )
            cond_text = "naik ≥" if resolved_cond == "above" else "turun ≤"
            await interaction.followup.send(
                f"🔔 Alert **#{alert_id}** aktif: **{display_ticker(symbol)}** {cond_text} "
                f"**{_fmt_price(float(harga_target))}** (harga saat ini: {_fmt_price(current_price)}).",
                ephemeral=True,
            )
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(name="alert_daftar", description="Lihat daftar price alert aktif Anda")
    async def alert_daftar_cmd(interaction: discord.Interaction) -> None:
        alerts = bot.storage.get_user_alerts(interaction.user.id)
        if not alerts:
            await interaction.response.send_message("ℹ️ Anda belum memiliki price alert aktif.", ephemeral=True)
            return

        lines = [
            f"• **#{a.id}** — **{display_ticker(a.symbol)}** "
            f"({'≥' if a.condition == 'above' else '≤'} {_fmt_price(a.target_price)})"
            for a in alerts
        ]
        await interaction.response.send_message(
            "🔔 **Daftar Price Alert Aktif:**\n" + "\n".join(lines),
            ephemeral=True,
        )

    @bot.tree.command(name="alert_hapus", description="Hapus price alert berdasarkan ID")
    @app_commands.describe(alert_id="ID alert yang ingin dihapus (lihat di /alert_daftar)")
    async def alert_hapus_cmd(interaction: discord.Interaction, alert_id: int) -> None:
        deleted = bot.storage.delete_alert(alert_id, interaction.user.id)
        if deleted:
            await interaction.response.send_message(f"🗑️ Alert **#{alert_id}** berhasil dihapus.", ephemeral=True)
        else:
            await interaction.response.send_message(f"⚠️ Alert **#{alert_id}** tidak ditemukan.", ephemeral=True)

    @bot.tree.command(
        name="jadwal_harian",
        description="Atur channel untuk ringkasan pasar BEI & BSJP otomatis (09:05, 15:35, 16:15 WIB)",
    )
    @app_commands.describe(
        aktif="Aktifkan (True) atau nonaktifkan (False) ringkasan harian",
        channel="Channel tujuan (kosongkan untuk channel saat ini)",
    )
    async def jadwal_harian_cmd(
        interaction: discord.Interaction,
        aktif: bool = True,
        channel: discord.TextChannel | None = None,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("⚠️ Perintah ini hanya bisa dijalankan di dalam server.", ephemeral=True)
            return

        if not aktif:
            bot.storage.set_daily_channel(interaction.guild_id, None)
            await interaction.response.send_message("🔕 Ringkasan pasar harian dinonaktifkan untuk server ini.")
            return

        target_channel_id = channel.id if channel else interaction.channel_id
        bot.storage.set_daily_channel(interaction.guild_id, target_channel_id)
        await interaction.response.send_message(
            f"✅ Ringkasan pasar BEI otomatis (09:05, **15:35 BSJP**, & 16:15 WIB) akan dikirim ke <#{target_channel_id}>."
        )

    @bot.tree.command(
        name="cek_aman",
        description="Checklist keamanan sebelum membeli saham BEI (khusus pemula)",
    )
    @app_commands.describe(kode_saham="Kode saham BEI yang ingin dicek (contoh: BBCA)")
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def cek_aman_cmd(interaction: discord.Interaction, kode_saham: str) -> None:
        await interaction.response.defer(thinking=True)
        try:
            analysis, tv = await asyncio.gather(
                asyncio.to_thread(analyze_stock, kode_saham, "6mo"),
                asyncio.to_thread(fetch_tradingview_consensus, kode_saham),
            )
            report = evaluate_safety_check(analysis)
            if report.rating == "AMAN":
                color, badge = discord.Color.green(), "🟢"
            elif report.rating == "HATI-HATI":
                color, badge = discord.Color.gold(), "🟡"
            else:
                color, badge = discord.Color.red(), "🔴"

            lines: list[str] = []
            for item in report.items:
                icon = "✅" if item.severity == "ok" else ("⚠️" if item.severity == "warn" else "🛑")
                lines.append(f"{icon} **{item.name}** — {item.detail}")

            embed = discord.Embed(
                title=f"{badge} Checklist Aman: {report.display_symbol} — {report.rating}",
                description=(
                    f"**{report.company_name}** | Harga: {_fmt_price(report.last_price)}\n"
                    f"**Lolos Cek:** `{report.passed_count}/{report.total_checks}` "
                    f"{score_bar(report.passed_count, report.total_checks, length=6, positive=report.rating != 'BERISIKO')}\n\n"
                    + "\n".join(lines)
                ),
                color=color,
            )
            apply_stock_branding(embed, report.display_symbol, author_label=f"Checklist Pemula • {report.display_symbol}")
            if tv is not None:
                embed.add_field(
                    name="Validasi Silang TradingView (1D)",
                    value=compare_signal_consensus(analysis.recommendation, tv),
                    inline=False,
                )
            embed.set_footer(text=DISCLAIMER_TEXT)
            safety_view = StockActionView(
                storage=bot.storage,
                symbol=analysis.symbol,
                build_analysis_embed_fn=build_analysis_embed,
                period="6mo",
            )
            await interaction.followup.send(embed=embed, view=safety_view)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(
        name="kalkulator_fee",
        description="Hitung fee broker beli/jual, profit bersih, dan harga impas (BEP)",
    )
    @app_commands.describe(
        harga_beli="Harga beli per lembar (Rp)",
        harga_jual="Harga jual per lembar (Rp)",
        lot="Jumlah lot (1 lot = 100 lembar)",
        fee_beli="Fee beli broker dalam % (default: 0.15)",
        fee_jual="Fee jual broker dalam % (default: 0.25)",
    )
    async def kalkulator_fee_cmd(
        interaction: discord.Interaction,
        harga_beli: app_commands.Range[int, 1, 1000000],
        harga_jual: app_commands.Range[int, 1, 1000000],
        lot: app_commands.Range[int, 1, 1000000],
        fee_beli: app_commands.Range[float, 0.0, 5.0] = 0.15,
        fee_jual: app_commands.Range[float, 0.0, 5.0] = 0.25,
    ) -> None:
        try:
            res = calculate_fee_and_bep(
                entry_price=float(harga_beli),
                exit_price=float(harga_jual),
                lots=int(lot),
                buy_fee_pct=float(fee_beli),
                sell_fee_pct=float(fee_jual),
            )
            color = discord.Color.green() if res.net_pnl_rp >= 0 else discord.Color.red()
            embed = discord.Embed(
                title="💸 Kalkulator Fee Broker & BEP",
                description=(
                    f"**Pembelian:** `{res.lots:,} lot` @ {_fmt_price(res.entry_price)} = Rp {res.gross_buy:,.0f}\n"
                    f"**Fee Beli ({res.buy_fee_pct:.2f}%):** Rp {res.buy_fee:,.0f} (Total modal: Rp {res.total_cost:,.0f})\n"
                    f"**Penjualan:** `{res.lots:,} lot` @ {_fmt_price(res.exit_price)} = Rp {res.gross_sell:,.0f}\n"
                    f"**Fee Jual ({res.sell_fee_pct:.2f}%):** Rp {res.sell_fee:,.0f} (Diterima: Rp {res.net_proceeds:,.0f})\n\n"
                    f"**Profit/Loss Bersih:** `Rp {res.net_pnl_rp:+,.0f}` (`{res.net_pnl_pct:+.2f}%`)\n"
                    f"**Harga Impas (BEP):** **{_fmt_price(res.bep_tick)}** *(eksak: Rp {res.bep_exact:,.2f})*"
                ),
                color=color,
            )
            embed.set_footer(text="Harga BEP dibulatkan ke atas sesuai fraksi harga (tick size) BEI.")
            await interaction.response.send_message(embed=embed)
        except StockDataError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(
        name="avg_down",
        description="Simulasi harga rata-rata baru & BEP jika melakukan average down/up",
    )
    @app_commands.describe(
        lot_lama="Jumlah lot yang dimiliki saat ini",
        avg_lama="Harga rata-rata beli saat ini (Rp)",
        lot_tambah="Jumlah lot tambahan yang akan dibeli",
        harga_tambah="Harga beli tambahan (Rp)",
        fee_beli="Fee beli broker dalam % (default: 0.15)",
        fee_jual="Fee jual broker dalam % (default: 0.25)",
    )
    async def avg_down_cmd(
        interaction: discord.Interaction,
        lot_lama: app_commands.Range[int, 1, 1000000],
        avg_lama: app_commands.Range[int, 1, 1000000],
        lot_tambah: app_commands.Range[int, 1, 1000000],
        harga_tambah: app_commands.Range[int, 1, 1000000],
        fee_beli: app_commands.Range[float, 0.0, 5.0] = 0.15,
        fee_jual: app_commands.Range[float, 0.0, 5.0] = 0.25,
    ) -> None:
        try:
            res = calculate_avg_down(
                current_lots=int(lot_lama),
                current_avg=float(avg_lama),
                add_lots=int(lot_tambah),
                add_price=float(harga_tambah),
                buy_fee_pct=float(fee_beli),
                sell_fee_pct=float(fee_jual),
            )
            embed = discord.Embed(
                title="📉 Simulasi Average Down / Up",
                description=(
                    f"**Posisi Lama:** `{res.current_lots:,} lot` @ {_fmt_price(res.current_avg)} "
                    f"(Modal: Rp {res.old_total_cost:,.0f})\n"
                    f"**Tambahan:** `{res.add_lots:,} lot` @ {_fmt_price(res.add_price)} "
                    f"(+fee: Rp {res.add_total_cost:,.0f})\n\n"
                    f"**Total Posisi Baru:** `{res.total_lots:,} lot` (Total modal: Rp {res.new_total_cost:,.0f})\n"
                    f"**Average Baru:** **Rp {res.new_avg:,.2f}**\n"
                    f"**BEP Jual Baru:** **{_fmt_price(res.new_bep_tick)}**\n"
                    f"**Floating P&L di harga {_fmt_price(res.add_price)}:** "
                    f"`{res.loss_before_pct:+.2f}%` → `{res.loss_after_pct:+.2f}%`"
                ),
                color=discord.Color.teal(),
            )
            embed.set_footer(
                text="Tips pemula: Jangan average down saham yang sedang downtrend kuat tanpa alasan jelas."
            )
            await interaction.response.send_message(embed=embed)
        except StockDataError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(
        name="kamus",
        description="Kamus istilah saham & indikator teknikal BEI dengan bahasa sederhana",
    )
    @app_commands.describe(istilah="Pilih atau ketik istilah (mis. ARA, BSJP, RSI, DIVIDEND_TRAP)")
    @app_commands.autocomplete(istilah=glossary_autocomplete)
    async def kamus_cmd(interaction: discord.Interaction, istilah: str) -> None:
        result = lookup_glossary(istilah)
        if result is None:
            available = ", ".join(f"`{k}`" for k in list(IDX_GLOSSARY.keys())[:15])
            await interaction.response.send_message(
                f"ℹ️ Istilah `{istilah}` tidak ditemukan. Contoh istilah yang tersedia:\n{available} ...",
                ephemeral=True,
            )
            return

        _, title, desc = result
        embed = discord.Embed(
            title=f"📖 Kamus Saham — {title}",
            description=desc,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Edukasi trading pemula BEI/IDX.")
        await interaction.response.send_message(embed=embed)

    @bot.tree.command(
        name="dividen",
        description="Cek informasi dividend yield, ex-date, dan riwayat dividen saham BEI",
    )
    @app_commands.describe(kode_saham="Kode saham BEI (contoh: BBCA, BBRI, ITMG)")
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def dividen_cmd(interaction: discord.Interaction, kode_saham: str) -> None:
        await interaction.response.defer(thinking=True)
        try:
            info = await asyncio.to_thread(fetch_dividend_info, kode_saham)
            yield_txt = f"{info.dividend_yield_pct:.2f}%" if info.dividend_yield_pct is not None else "-"
            rate_txt = f"Rp {info.dividend_rate:,.0f}/lembar" if info.dividend_rate is not None else "-"
            payout_txt = f"{info.payout_ratio_pct:.1f}%" if info.payout_ratio_pct is not None else "-"
            ex_txt = info.ex_dividend_date or "-"

            history_lines = (
                "\n".join(f"• {d}: Rp {amt:,.2f}/lembar" for d, amt in info.recent_payouts)
                if info.recent_payouts
                else "Belum ada riwayat dividen tercatat."
            )

            embed = discord.Embed(
                title=f"💰 Info Dividen — {info.display_symbol} ({info.company_name})",
                description=(
                    f"**Dividend Yield:** `{yield_txt}`\n"
                    f"**Dividen Tahunan:** {rate_txt}\n"
                    f"**Payout Ratio:** {payout_txt}\n"
                    f"**Ex-Dividend Date:** {ex_txt}"
                ),
                color=discord.Color.gold(),
            )
            apply_stock_branding(embed, info.display_symbol, author_label=f"Dividen • {info.display_symbol}")
            embed.add_field(name="Riwayat Pembagian Terakhir", value=history_lines, inline=False)
            embed.set_footer(
                text="⚠️ Waspadai dividend trap: harga saham sering turun setelah ex-date. " + DISCLAIMER_TEXT
            )
            await interaction.followup.send(embed=embed)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(
        name="makro",
        description="Ringkasan sentimen makro global & komoditas (USD/IDR, S&P 500, Hang Seng, Emas, Minyak)",
    )
    async def makro_cmd(interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        macro = await asyncio.to_thread(fetch_macro_context)
        if not macro.quotes:
            await interaction.followup.send("⚠️ Data makro global sementara tidak tersedia.")
            return

        if macro.risk_tone == "RISK-ON":
            color, icon = discord.Color.green(), "🟢"
        elif macro.risk_tone == "RISK-OFF":
            color, icon = discord.Color.red(), "🔴"
        else:
            color, icon = discord.Color.gold(), "🟡"

        embed = discord.Embed(
            title=f"{icon} Konteks Makro & Komoditas — {macro.risk_tone}",
            description=f"{macro.note}\n\n{format_macro_lines(macro)}",
            color=color,
        )
        embed.set_footer(
            text="Tips: USD/IDR naik berarti Rupiah melemah (biasanya tekanan bagi IHSG). " + DISCLAIMER_TEXT
        )
        await interaction.followup.send(embed=embed, view=MacroActionView())

    @bot.tree.command(
        name="berita",
        description="Lihat berita lokal terbaru & sentimen kata kunci untuk saham BEI",
    )
    @app_commands.describe(kode_saham="Kode saham BEI (contoh: BBCA, TLKM)")
    @app_commands.autocomplete(kode_saham=ticker_autocomplete)
    async def berita_cmd(interaction: discord.Interaction, kode_saham: str) -> None:
        await interaction.response.defer(thinking=True)
        try:
            code, local_items = await asyncio.to_thread(fetch_local_news_rss, kode_saham, 5)
            if local_items:
                summary = summarize_news_sentiment(local_items)
                if summary.label == "POSITIF":
                    color, s_icon = discord.Color.green(), "🟢"
                elif summary.label == "NEGATIF":
                    color, s_icon = discord.Color.red(), "🔴"
                else:
                    color, s_icon = discord.Color.blurple(), "🟡"

                lines: list[str] = []
                for item in local_items:
                    badge = "🟢" if item.sentiment == "POSITIF" else ("🔴" if item.sentiment == "NEGATIF" else "⚪")
                    title_part = f"[{item.title}]({item.link})" if item.link else f"**{item.title}**"
                    lines.append(f"{badge} {title_part}\n  _{item.source} • {item.published_at} • {item.sentiment}_")

                embed = discord.Embed(
                    title=f"📰 Berita & Sentimen — {code} ({s_icon} {summary.label})",
                    description=(
                        f"Sentimen judul: `+{summary.positive_count} positif` | "
                        f"`{summary.neutral_count} netral` | `-{summary.negative_count} negatif`\n\n"
                        + "\n\n".join(lines)
                    ),
                    color=color,
                )
                apply_stock_branding(embed, code, author_label=f"Berita & Sentimen • {code}")
                embed.set_footer(
                    text="Sumber: RSS Berita Indonesia (Google News ID) • Sentimen berbasis kata kunci otomatis."
                )
                await interaction.followup.send(embed=embed)
                return

            # Fallback ke Yahoo Finance news jika RSS lokal kosong
            code, items = await asyncio.to_thread(fetch_stock_news, kode_saham, 5)
            if not items:
                await interaction.followup.send(
                    f"ℹ️ Belum ada berita terbaru untuk **{code}**."
                )
                return

            lines = []
            for item in items:
                title_part = f"[{item.title}]({item.link})" if item.link else f"**{item.title}**"
                lines.append(f"• {title_part}\n  _{item.publisher} • {item.published_at}_")

            embed = discord.Embed(
                title=f"📰 Berita Terbaru — {code}",
                description="\n\n".join(lines),
                color=discord.Color.blurple(),
            )
            apply_stock_branding(embed, code, author_label=f"Berita Emiten • {code}")
            embed.set_footer(text="Sumber: Yahoo Finance. Selalu verifikasi berita dari sumber resmi.")
            await interaction.followup.send(embed=embed)
        except StockDataError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @bot.tree.command(name="bantuan", description="Panduan penggunaan bot analisis saham BEI")
    async def bantuan_cmd(interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="📘 Panduan IDX Signal Bot",
            description="Bot analisis teknikal & sinyal **BUY / SELL / HOLD** untuk saham Indonesia (BEI/IDX).",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Analisis & Screener",
            value=(
                "• `/analisis <kode_saham> [periode]` — Analisis lengkap + ringkasan bahasa awam + chart + TP/SL\n"
                "• `/cek_aman <kode_saham>` — Checklist keamanan sebelum beli (khusus pemula)\n"
                "• `/cari_harga <min> <max> [filter]` — Cari saham di rentang harga + analisisnya\n"
                "• `/screener <kategori> [filter]` — Scan sinyal per sektor (`buy_only`, `oversold`, `volume_tinggi`, dll.)\n"
                "• `/bsjp [kategori] [harga_min] [harga_max] [skor_min]` — Screener BSJP (Beli Sore Jual Pagi) + TP/SL ketat\n"
                "• `/bandingkan <saham1> <saham2>` — Bandingkan 2 saham secara berdampingan\n"
                "• `/backtest <kode_saham> [periode]` — Uji win rate strategi MA Cross 9/26 + RSI\n"
                "• `/ihsg` — Ringkasan IHSG, blue chip, TradingView & konteks makro\n"
                "• `/makro` — Sentimen makro global & komoditas (USD/IDR, S&P 500, HSI, Emas, Minyak)"
            ),
            inline=False,
        )
        embed.add_field(
            name="Kalkulator, Edukasi & Info",
            value=(
                "• `/kalkulator_lot <modal> <risiko%> <saham>` — Hitung jumlah lot BEI sesuai manajemen risiko\n"
                "• `/kalkulator_fee <beli> <jual> <lot>` — Hitung fee broker, profit bersih & BEP\n"
                "• `/avg_down <lot_lama> <avg_lama> <lot_baru> <harga_baru>` — Simulasi average down & BEP baru\n"
                "• `/kamus <istilah>` — Kamus istilah saham BEI & indikator teknikal\n"
                "• `/dividen <kode_saham>` — Yield, ex-date, dan riwayat dividen\n"
                "• `/berita <kode_saham>` — Berita terbaru emiten"
            ),
            inline=False,
        )
        embed.add_field(
            name="Simulasi, Jurnal & Notifikasi",
            value=(
                "• `/simulasi beli|jual|limit_beli|limit_jual|order|batal|portofolio|ringkasan|riwayat|reset` — Paper trading + limit order otomatis & ringkasan EOD 16:15 WIB\n"
                "• `/jurnal catat|daftar|statistik|hapus` — Jurnal & evaluasi win rate trading\n"
                "• `/watchlist tambah|hapus|cek` — Kelola daftar pantauan saham Anda\n"
                "• `/alert_tambah|alert_daftar|alert_hapus` — Notifikasi harga otomatis\n"
                "• `/jadwal_harian` — Ringkasan pasar otomatis 09:05, 15:35 (BSJP), & 16:15 WIB"
            ),
            inline=False,
        )
        embed.set_footer(text=DISCLAIMER_TEXT)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    return bot


def main() -> None:
    """Entrypoint to run the Discord bot."""
    settings = Settings.from_env()
    logging.getLogger().setLevel(getattr(logging, settings.log_level, logging.INFO))

    if not settings.discord_token:
        logger.error("DISCORD_TOKEN belum diatur! Salin .env.example menjadi .env dan isi DISCORD_TOKEN.")
        sys.exit(1)

    bot = create_bot(settings)
    bot.run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
