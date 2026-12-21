"""Interactive Discord UI Views (clickable buttons) for IDX Signal Bot."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

import discord

from src.analyzer import (
    StockDataError,
    analyze_stock,
    display_ticker,
    fetch_latest_prices,
    normalize_idx_ticker,
)
from src.beginner import (
    evaluate_safety_check,
    fetch_dividend_info,
    fetch_stock_news,
)
from src.branding import apply_stock_branding, score_bar
from src.config import DISCLAIMER_TEXT
from src.sources import (
    compare_signal_consensus,
    fetch_local_news_rss,
    fetch_macro_context,
    fetch_tradingview_consensus,
    format_macro_lines,
    summarize_news_sentiment,
)
from src.storage import BotStorage

logger = logging.getLogger("idx-signal-bot")
JAKARTA_TZ = ZoneInfo("Asia/Jakarta")


def _fmt_price(value: float | None, currency: str = "IDR") -> str:
    if value is None:
        return "-"
    prefix = "Rp " if currency == "IDR" else ""
    return f"{prefix}{value:,.0f}" if value >= 10 else f"{prefix}{value:,.2f}"


class StockActionView(discord.ui.View):
    """Interactive action buttons attached to stock analysis & safety check embeds."""

    def __init__(
        self,
        storage: BotStorage,
        symbol: str,
        build_analysis_embed_fn: Callable,
        build_paper_eod_embed_fn: Callable | None = None,
        period: str = "6mo",
        timeout: float | None = 300,
    ) -> None:
        super().__init__(timeout=timeout)
        self.storage = storage
        self.symbol = normalize_idx_ticker(symbol)
        self.code = display_ticker(self.symbol)
        self.period = period
        self._build_analysis_embed = build_analysis_embed_fn
        self._build_paper_eod_embed = build_paper_eod_embed_fn

        if self.code == "IHSG":
            self.quick_buy_btn.disabled = True
            self.dividend_btn.disabled = True

    @discord.ui.button(label="Watchlist", emoji="⭐", style=discord.ButtonStyle.secondary, row=0)
    async def watchlist_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        added = self.storage.add_watchlist(interaction.user.id, self.symbol)
        if added:
            await interaction.response.send_message(
                f"⭐ **{self.code}** berhasil ditambahkan ke watchlist Anda!", ephemeral=True
            )
        else:
            removed = self.storage.remove_watchlist(interaction.user.id, self.symbol)
            if removed:
                await interaction.response.send_message(
                    f"🗑️ **{self.code}** dihapus dari watchlist Anda.", ephemeral=True
                )

    @discord.ui.button(label="Cek Aman", emoji="🛡️", style=discord.ButtonStyle.primary, row=0)
    async def safety_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            analysis, tv = await asyncio.gather(
                asyncio.to_thread(analyze_stock, self.symbol, self.period),
                asyncio.to_thread(fetch_tradingview_consensus, self.symbol),
            )
            report = evaluate_safety_check(analysis)
            color = (
                discord.Color.green()
                if report.rating == "AMAN"
                else (discord.Color.gold() if report.rating == "HATI-HATI" else discord.Color.red())
            )
            badge = "🟢" if report.rating == "AMAN" else ("🟡" if report.rating == "HATI-HATI" else "🔴")
            lines = [
                f"{'✅' if i.severity == 'ok' else ('⚠️' if i.severity == 'warn' else '🛑')} **{i.name}** — {i.detail}"
                for i in report.items
            ]
            embed = discord.Embed(
                title=f"{badge} Checklist Aman: {report.display_symbol} — {report.rating}",
                description=(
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
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"⚠️ Gagal menjalankan cek aman: {exc}", ephemeral=True)

    @discord.ui.button(label="Berita", emoji="📰", style=discord.ButtonStyle.secondary, row=0)
    async def news_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            code, local_items = await asyncio.to_thread(fetch_local_news_rss, self.symbol, 5)
            if local_items:
                summary = summarize_news_sentiment(local_items)
                color = (
                    discord.Color.green()
                    if summary.label == "POSITIF"
                    else (discord.Color.red() if summary.label == "NEGATIF" else discord.Color.blurple())
                )
                lines = [
                    f"{'🟢' if i.sentiment == 'POSITIF' else ('🔴' if i.sentiment == 'NEGATIF' else '⚪')} "
                    f"{f'[{i.title}]({i.link})' if i.link else f'**{i.title}**'}\n"
                    f"  _{i.source} • {i.published_at} • {i.sentiment}_"
                    for i in local_items
                ]
                embed = discord.Embed(
                    title=f"📰 Berita & Sentimen — {code} ({summary.label})",
                    description="\n\n".join(lines),
                    color=color,
                )
                apply_stock_branding(embed, code, author_label=f"Berita & Sentimen • {code}")
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            code, items = await asyncio.to_thread(fetch_stock_news, self.symbol, 5)
            if not items:
                await interaction.followup.send(f"ℹ️ Belum ada berita terbaru untuk **{code}**.", ephemeral=True)
                return
            lines = [
                f"• {f'[{i.title}]({i.link})' if i.link else f'**{i.title}**'}\n  _{i.publisher} • {i.published_at}_"
                for i in items
            ]
            embed = discord.Embed(title=f"📰 Berita Terbaru — {code}", description="\n\n".join(lines), color=discord.Color.blurple())
            apply_stock_branding(embed, code, author_label=f"Berita Emiten • {code}")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"⚠️ Gagal memuat berita: {exc}", ephemeral=True)

    @discord.ui.button(label="Dividen", emoji="💰", style=discord.ButtonStyle.secondary, row=1)
    async def dividend_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            info = await asyncio.to_thread(fetch_dividend_info, self.symbol)
            yield_txt = f"{info.dividend_yield_pct:.2f}%" if info.dividend_yield_pct is not None else "-"
            rate_txt = f"Rp {info.dividend_rate:,.0f}/lembar" if info.dividend_rate is not None else "-"
            payout_txt = f"{info.payout_ratio_pct:.1f}%" if info.payout_ratio_pct is not None else "-"
            history_lines = (
                "\n".join(f"• {d}: Rp {amt:,.2f}/lembar" for d, amt in info.recent_payouts)
                if info.recent_payouts
                else "Belum ada riwayat dividen tercatat."
            )
            embed = discord.Embed(
                title=f"💰 Info Dividen — {info.display_symbol}",
                description=(
                    f"**Yield:** `{yield_txt}` | **Payout:** `{payout_txt}`\n"
                    f"**Dividen/thn:** {rate_txt} | **Ex-Date:** {info.ex_dividend_date or '-'}"
                ),
                color=discord.Color.gold(),
            )
            apply_stock_branding(embed, info.display_symbol, author_label=f"Dividen • {info.display_symbol}")
            embed.add_field(name="Riwayat Terakhir", value=history_lines, inline=False)
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"⚠️ Gagal mengambil data dividen: {exc}", ephemeral=True)

    @discord.ui.button(label="Simulasi Beli 1 Lot", emoji="⚡", style=discord.ButtonStyle.success, row=1)
    async def quick_buy_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            prices = await asyncio.to_thread(fetch_latest_prices, [self.symbol])
            cur_price = prices.get(self.symbol)
            if not cur_price:
                await interaction.followup.send(f"⚠️ Harga pasar **{self.code}** tidak ditemukan.", ephemeral=True)
                return
            tx = self.storage.paper_buy(interaction.user.id, self.symbol, lots=1, price=cur_price)
            self.storage.set_paper_notify_channel(interaction.user.id, interaction.channel_id)
            pf = self.storage.get_paper_portfolio(interaction.user.id)
            await interaction.followup.send(
                f"🟢 **Simulasi Beli 1 Lot {self.code}** berhasil @ **{_fmt_price(tx.price)}**\n"
                f"Fee (0,15%): Rp {tx.fee:,.0f} | Total: Rp {tx.total:,.0f}\n"
                f"Sisa saldo virtual: **Rp {pf.cash:,.0f}**",
                ephemeral=True,
            )
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True)
        try:
            analysis, tv = await asyncio.gather(
                asyncio.to_thread(analyze_stock, self.symbol, self.period),
                asyncio.to_thread(fetch_tradingview_consensus, self.symbol),
            )
            embed = self._build_analysis_embed(analysis, tv=tv)
            if interaction.message and interaction.message.attachments:
                embed.set_image(url=interaction.message.attachments[0].url)
            await interaction.edit_original_response(embed=embed, view=self)
        except Exception as exc:
            await interaction.followup.send(f"⚠️ Gagal memperbarui analisis: {exc}", ephemeral=True)


class BSJPActionView(discord.ui.View):
    """Quick action buttons attached to the BSJP screener embed."""

    def __init__(
        self,
        storage: BotStorage,
        top_symbol: str,
        build_analysis_embed_fn: Callable,
        timeout: float | None = 300,
    ) -> None:
        super().__init__(timeout=timeout)
        self.storage = storage
        self.symbol = normalize_idx_ticker(top_symbol)
        self.code = display_ticker(self.symbol)
        self._build_analysis_embed = build_analysis_embed_fn

        self.analyze_btn.label = f"Analisis {self.code}"
        self.watchlist_btn.label = f"Watchlist {self.code}"
        self.buy_btn.label = f"Beli 1 Lot {self.code}"

    @discord.ui.button(label="Analisis Top", emoji="🔍", style=discord.ButtonStyle.primary, row=0)
    async def analyze_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            analysis, tv = await asyncio.gather(
                asyncio.to_thread(analyze_stock, self.symbol, "6mo"),
                asyncio.to_thread(fetch_tradingview_consensus, self.symbol),
            )
            embed = self._build_analysis_embed(analysis, tv=tv)
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"⚠️ Gagal menganalisis {self.code}: {exc}", ephemeral=True)

    @discord.ui.button(label="Watchlist Top", emoji="⭐", style=discord.ButtonStyle.secondary, row=0)
    async def watchlist_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        added = self.storage.add_watchlist(interaction.user.id, self.symbol)
        if added:
            await interaction.response.send_message(f"⭐ **{self.code}** ditambahkan ke watchlist Anda!", ephemeral=True)
        else:
            await interaction.response.send_message(f"ℹ️ **{self.code}** sudah ada di watchlist Anda.", ephemeral=True)

    @discord.ui.button(label="Beli 1 Lot", emoji="⚡", style=discord.ButtonStyle.success, row=0)
    async def buy_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            prices = await asyncio.to_thread(fetch_latest_prices, [self.symbol])
            cur_price = prices.get(self.symbol)
            if not cur_price:
                await interaction.followup.send(f"⚠️ Harga **{self.code}** tidak ditemukan.", ephemeral=True)
                return
            tx = self.storage.paper_buy(interaction.user.id, self.symbol, lots=1, price=cur_price)
            self.storage.set_paper_notify_channel(interaction.user.id, interaction.channel_id)
            await interaction.followup.send(
                f"🟢 Simulasi BSJP **1 lot {self.code}** @ **{_fmt_price(tx.price)}** berhasil (Total Rp {tx.total:,.0f}).",
                ephemeral=True,
            )
        except (StockDataError, ValueError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class PortfolioActionView(discord.ui.View):
    """Interactive buttons attached to paper trading portfolio and EOD summary embeds."""

    def __init__(
        self,
        storage: BotStorage,
        user_id: int,
        display_name: str,
        build_eod_embed_fn: Callable,
        timeout: float | None = 300,
    ) -> None:
        super().__init__(timeout=timeout)
        self.storage = storage
        self.user_id = user_id
        self.display_name = display_name
        self._build_eod_embed = build_eod_embed_fn

    @discord.ui.button(label="Order Limit", emoji="📋", style=discord.ButtonStyle.primary, row=0)
    async def orders_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        orders = self.storage.get_user_orders(interaction.user.id, status="OPEN", limit=15)
        if not orders:
            await interaction.response.send_message("ℹ️ Anda tidak memiliki limit order `OPEN`.", ephemeral=True)
            return
        lines = [
            f"⏳ **#{o.id} {o.side} {display_ticker(o.symbol)}** `{o.lots:,} lot` @ {_fmt_price(o.limit_price)}"
            for o in orders
        ]
        embed = discord.Embed(
            title=f"📋 Limit Order OPEN — {interaction.user.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Riwayat", emoji="🧾", style=discord.ButtonStyle.secondary, row=0)
    async def history_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        txs = self.storage.get_paper_transactions(interaction.user.id, limit=10)
        if not txs:
            await interaction.response.send_message("ℹ️ Belum ada riwayat transaksi simulasi.", ephemeral=True)
            return
        lines = []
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

    @discord.ui.button(label="Refresh EOD", emoji="🔄", style=discord.ButtonStyle.success, row=0)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True)
        pf = self.storage.get_paper_portfolio(self.user_id)
        symbols = [p.symbol for p in pf.positions]
        latest_prices: dict[str, float] = {}
        if symbols:
            try:
                latest_prices = await asyncio.to_thread(fetch_latest_prices, symbols)
            except Exception:
                latest_prices = {}
        date_str = datetime.now(JAKARTA_TZ).strftime("%Y-%m-%d")
        embed = self._build_eod_embed(
            storage=self.storage,
            user_id=self.user_id,
            display_name=self.display_name,
            latest_prices=latest_prices,
            date_str=date_str,
            title_prefix="📊 Ringkasan Akhir Pasar (Simulasi)",
            save_snapshot=False,
        )
        await interaction.edit_original_response(embed=embed, view=self)


class MacroActionView(discord.ui.View):
    """Refresh button for the /makro embed."""

    def __init__(self, timeout: float | None = 300) -> None:
        super().__init__(timeout=timeout)

    @discord.ui.button(label="Refresh Makro", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(thinking=True)
        macro = await asyncio.to_thread(fetch_macro_context)
        if not macro.quotes:
            await interaction.followup.send("⚠️ Data makro global sementara tidak tersedia.", ephemeral=True)
            return
        color = (
            discord.Color.green()
            if macro.risk_tone == "RISK-ON"
            else (discord.Color.red() if macro.risk_tone == "RISK-OFF" else discord.Color.gold())
        )
        icon = "🟢" if macro.risk_tone == "RISK-ON" else ("🔴" if macro.risk_tone == "RISK-OFF" else "🟡")
        embed = discord.Embed(
            title=f"{icon} Konteks Makro & Komoditas — {macro.risk_tone}",
            description=f"{macro.note}\n\n{format_macro_lines(macro)}",
            color=color,
        )
        embed.set_footer(
            text="Tips: USD/IDR naik berarti Rupiah melemah (biasanya tekanan bagi IHSG). " + DISCLAIMER_TEXT
        )
        await interaction.edit_original_response(embed=embed, view=self)
