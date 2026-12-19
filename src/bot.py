"""Discord Bot for Indonesian Stock (IDX / BEI) analysis and BUY/SELL/HOLD signals."""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

from src.analyzer import (
    StockAnalysis,
    StockDataError,
    analyze_stock,
    find_stocks_in_price_range,
)
from src.chart import generate_analysis_chart
from src.config import DISCLAIMER_TEXT, IDX_CATEGORIES, IDX_STOCK_UNIVERSE, Settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("idx-signal-bot")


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
    ma9_text = _fmt_price(analysis.ma_9, analysis.currency)
    ma26_text = _fmt_price(analysis.ma_26, analysis.currency)
    embed.add_field(
        name="Indikator Teknikal",
        value=(
            f"**RSI (14):** {rsi_text}\n"
            f"**MA 9 / MA 26:** {ma9_text} / {ma26_text}\n"
            f"**MA Cross:** {analysis.ma_cross_status}"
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


class IDXStockBot(commands.Bot):
    """Discord bot with slash commands for Indonesian stock analysis."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix=settings.command_prefix, intents=intents)
        self.settings = settings

    async def setup_hook(self) -> None:
        if self.settings.guild_id:
            guild = discord.Object(id=self.settings.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Slash commands synced to guild %s", self.settings.guild_id)
        else:
            await self.tree.sync()
            logger.info("Slash commands synced globally")

    async def on_ready(self) -> None:
        logger.info("Bot login sebagai %s (ID: %s)", self.user, self.user.id if self.user else "-")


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


def create_bot(settings: Settings) -> IDXStockBot:
    """Create and configure bot instance with all slash commands."""
    bot = IDXStockBot(settings)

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
    @app_commands.describe(kategori="Pilih kategori sektor/indeks saham BEI")
    async def screener_cmd(
        interaction: discord.Interaction,
        kategori: Literal["bluechip", "perbankan", "energi", "telko_tech", "konsumer"] = "bluechip",
    ) -> None:
        await interaction.response.defer(thinking=True)
        tickers = IDX_CATEGORIES.get(kategori, IDX_CATEGORIES["bluechip"])
        results = await asyncio.gather(
            *(asyncio.to_thread(analyze_stock, t, "6mo") for t in tickers),
            return_exceptions=True,
        )

        valid: list[StockAnalysis] = [r for r in results if isinstance(r, StockAnalysis)]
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
            title=f"📊 Screener Saham BEI — Kategori: {kategori.upper()}",
            description="\n".join(lines) if lines else "Tidak ada data yang berhasil dimuat.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=DISCLAIMER_TEXT)
        await interaction.followup.send(embed=embed)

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
                        f"**RSI (14):** {rsi}\n"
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
    )
    async def cari_harga_cmd(
        interaction: discord.Interaction,
        harga_min: app_commands.Range[int, 1, 1000000],
        harga_max: app_commands.Range[int, 1, 1000000],
        periode: Literal["3mo", "6mo", "1y"] = "6mo",
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            results, total_matched = await asyncio.to_thread(
                find_stocks_in_price_range,
                float(harga_min),
                float(harga_max),
                periode,
                10,
            )

            if not results:
                await interaction.followup.send(
                    f"ℹ️ Tidak ditemukan saham pada daftar pantauan BEI di rentang harga "
                    f"**Rp {harga_min:,} – Rp {harga_max:,}**. Coba perluas rentang harga."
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
                f"\n\n*Menampilkan 10 dari {total_matched} saham yang cocok.*"
                if total_matched > len(results)
                else ""
            )

            summary_embed = discord.Embed(
                title=f"🔍 Saham BEI di Rentang Harga Rp {harga_min:,} – Rp {harga_max:,}",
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
                "• `/analisis <kode_saham> [periode]` — Analisis lengkap + chart + TP/SL (mendukung autocomplete)\n"
                "• `/cari_harga <harga_min> <harga_max> [periode]` — Cari saham di rentang harga tertentu (misal `100` s/d `200`) & analisisnya\n"
                "• `/ihsg` — Ringkasan IHSG & saham blue chip utama\n"
                "• `/screener <kategori>` — Scan sinyal saham per sektor (`bluechip`, `perbankan`, `energi`, `telko_tech`, `konsumer`)\n"
                "• `/bandingkan <saham1> <saham2>` — Bandingkan 2 saham secara berdampingan (mendukung autocomplete)\n"
                "• `/bantuan` — Menampilkan panduan ini"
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
