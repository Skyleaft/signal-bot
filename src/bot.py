"""Discord Bot for Indonesian Stock (IDX / BEI) analysis and BUY/SELL/HOLD signals."""

from __future__ import annotations

import asyncio
import logging
import sys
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
from src.chart import generate_analysis_chart
from src.config import DISCLAIMER_TEXT, IDX_CATEGORIES, IDX_STOCK_UNIVERSE, Settings
from src.storage import BotStorage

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


def build_analysis_embed(analysis: StockAnalysis) -> discord.Embed:
    """Build a rich Discord Embed from StockAnalysis."""
    color, badge = _rec_style(analysis.recommendation)
    sign = "+" if analysis.change >= 0 else ""

    embed = discord.Embed(
        title=f"{badge} {analysis.display_symbol} — {analysis.company_name}",
        description=(
            f"**Rekomendasi:** `{analysis.recommendation}` "
            f"(Skor: `{analysis.score:+d}/{analysis.max_score}` | Keyakinan: `{analysis.confidence_pct}%`)\n"
            f"**Sektor:** {analysis.sector}"
        ),
        color=color,
    )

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
    if top.signals:
        embed.add_field(
            name=f"⭐ Alasan Kandidat Teratas ({top.display_symbol})",
            value="\n".join(f"• {s}" for s in top.signals[:5]),
            inline=False,
        )

    embed.set_footer(
        text=(
            f"Dipindai: {total_scanned} saham | Entry ideal: 15:30–15:50 WIB | Exit pagi: 09:00–09:30 WIB. "
            + DISCLAIMER_TEXT
        )
    )
    return embed


class IDXStockBot(commands.Bot):
    """Discord bot with slash commands and background alerts for Indonesian stocks."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix=settings.command_prefix, intents=intents)
        self.settings = settings
        self.storage = BotStorage(settings.db_path)
        self._last_daily_slot: str | None = None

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
        self.daily_summary_loop.start()

    async def close(self) -> None:
        self.alert_checker_loop.cancel()
        self.daily_summary_loop.cancel()
        self.storage.close()
        await super().close()

    async def on_ready(self) -> None:
        logger.info("Bot login sebagai %s (ID: %s)", self.user, self.user.id if self.user else "-")

    @tasks.loop(minutes=5)
    async def alert_checker_loop(self) -> None:
        """Periodically check active price alerts and notify users."""
        alerts = self.storage.get_active_alerts()
        if not alerts:
            return

        symbols = sorted({a.symbol for a in alerts})
        try:
            prices = await asyncio.to_thread(fetch_latest_prices, symbols)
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
                candidates, total_scanned = await asyncio.to_thread(
                    screen_bsjp, None, None, None, 5, 5, "3mo"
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
            )
            for ch_id in channels:
                channel = self.get_channel(ch_id)
                if isinstance(channel, discord.abc.Messageable):
                    try:
                        await channel.send(embed=embed)
                    except Exception:
                        logger.warning("Gagal mengirim sinyal BSJP ke channel %s", ch_id)
            return

        tickers = ["IHSG", *IDX_CATEGORIES["bluechip"][:6]]
        results = await asyncio.gather(
            *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
            return_exceptions=True,
        )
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
        embed.set_footer(text=DISCLAIMER_TEXT)

        for ch_id in channels:
            channel = self.get_channel(ch_id)
            if isinstance(channel, discord.abc.Messageable):
                try:
                    await channel.send(embed=embed)
                except Exception:
                    logger.warning("Gagal mengirim ringkasan harian ke channel %s", ch_id)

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
            analysis = await asyncio.to_thread(analyze_stock, kode_saham, periode)
            embed = build_analysis_embed(analysis)
            chart_buf = await asyncio.to_thread(generate_analysis_chart, analysis)
            if chart_buf is not None:
                file = discord.File(chart_buf, filename=f"{analysis.display_symbol}_chart.png")
                embed.set_image(url=f"attachment://{analysis.display_symbol}_chart.png")
                await interaction.followup.send(embed=embed, file=file)
            else:
                await interaction.followup.send(embed=embed)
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
            results = await asyncio.gather(
                *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
                return_exceptions=True,
            )

            ihsg_res = results[0]
            if isinstance(ihsg_res, Exception):
                await interaction.followup.send(f"⚠️ Gagal mengambil data IHSG: {ihsg_res}")
                return

            embed = build_analysis_embed(ihsg_res)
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
            await interaction.followup.send(embed=embed)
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
            candidates, total_scanned = await asyncio.to_thread(
                screen_bsjp,
                symbols,
                float(harga_min) if harga_min is not None else None,
                float(harga_max) if harga_max is not None else None,
                skor_min,
                8,
                "3mo",
            )
            embed = build_bsjp_embed(
                candidates=candidates,
                kategori=kategori,
                min_score=skor_min,
                total_scanned=total_scanned,
            )

            if tampilkan_chart and candidates and candidates[0].analysis is not None:
                top_analysis = candidates[0].analysis
                chart_buf = await asyncio.to_thread(generate_analysis_chart, top_analysis)
                if chart_buf is not None:
                    filename = f"{top_analysis.display_symbol}_bsjp.png"
                    file = discord.File(chart_buf, filename=filename)
                    embed.set_image(url=f"attachment://{filename}")
                    await interaction.followup.send(embed=embed, file=file)
                    return

            await interaction.followup.send(embed=embed)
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
            top_embed = build_analysis_embed(top_pick)
            top_embed.title = f"⭐ Kandidat Teratas: {top_embed.title}"

            chart_buf = await asyncio.to_thread(generate_analysis_chart, top_pick)
            if chart_buf is not None:
                file = discord.File(chart_buf, filename=f"{top_pick.display_symbol}_chart.png")
                top_embed.set_image(url=f"attachment://{top_pick.display_symbol}_chart.png")
                await interaction.followup.send(embeds=[summary_embed, top_embed], file=file)
            else:
                await interaction.followup.send(embeds=[summary_embed, top_embed])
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
            await interaction.followup.send(embed=embed)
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

    @bot.tree.command(name="bantuan", description="Panduan penggunaan bot analisis saham BEI")
    async def bantuan_cmd(interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="📘 Panduan IDX Signal Bot",
            description="Bot analisis teknikal & sinyal **BUY / SELL / HOLD** untuk saham Indonesia (BEI/IDX).",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Daftar Perintah",
            value=(
                "• `/analisis <kode_saham> [periode]` — Analisis lengkap (RSI, MFI, OBV, MA Cross 9/26) + chart + TP/SL\n"
                "• `/cari_harga <min> <max> [filter]` — Cari saham di rentang harga + analisisnya\n"
                "• `/screener <kategori> [filter]` — Scan sinyal per sektor (`buy_only`, `oversold`, `volume_tinggi`, dll.)\n"
                "• `/bsjp [kategori] [harga_min] [harga_max] [skor_min]` — Screener BSJP (Beli Sore Jual Pagi) + TP/SL ketat\n"
                "• `/bandingkan <saham1> <saham2>` — Bandingkan 2 saham secara berdampingan\n"
                "• `/kalkulator_lot <modal> <risiko%> <saham>` — Hitung jumlah lot BEI sesuai manajemen risiko\n"
                "• `/backtest <kode_saham> [periode]` — Uji win rate strategi MA Cross 9/26 + RSI\n"
                "• `/watchlist tambah|hapus|cek` — Kelola daftar pantauan saham Anda\n"
                "• `/alert_tambah|alert_daftar|alert_hapus` — Notifikasi harga otomatis\n"
                "• `/jadwal_harian` — Ringkasan pasar otomatis 09:05, 15:35 (BSJP), & 16:15 WIB\n"
                "• `/ihsg` — Ringkasan IHSG & saham blue chip utama"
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
