"""Technical chart generator for IDX stock analysis."""

from __future__ import annotations

import io
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from src.analyzer import StockAnalysis


def generate_analysis_chart(analysis: StockAnalysis) -> io.BytesIO | None:
    """Render a dark-themed Price + SMA/BB + RSI chart to an in-memory PNG buffer."""
    df = analysis.history
    if df is None or df.empty:
        return None

    plot_df = df.tail(90).copy()
    dates = plot_df.index

    fig, (ax_price, ax_vol, ax_rsi) = plt.subplots(
        3,
        1,
        figsize=(10, 7.2),
        gridspec_kw={"height_ratios": [3.2, 1.0, 1.2]},
        sharex=True,
    )

    bg_color = "#1e1f22"
    panel_color = "#2b2d31"
    text_color = "#e5e7eb"
    grid_color = "#3f4147"

    fig.patch.set_facecolor(bg_color)
    for ax in (ax_price, ax_vol, ax_rsi):
        ax.set_facecolor(panel_color)
        ax.tick_params(colors=text_color, labelsize=8)
        ax.grid(color=grid_color, linestyle="--", linewidth=0.5, alpha=0.6)
        for spine in ax.spines.values():
            spine.set_color(grid_color)

    # Price & Moving Averages
    ax_price.plot(dates, plot_df["Close"], color="#60a5fa", linewidth=1.9, label="Close")
    if "MA_9" in plot_df and plot_df["MA_9"].notna().any():
        ax_price.plot(dates, plot_df["MA_9"], color="#facc15", linewidth=1.2, label="MA 9")
    if "MA_26" in plot_df and plot_df["MA_26"].notna().any():
        ax_price.plot(dates, plot_df["MA_26"], color="#f97316", linewidth=1.2, label="MA 26")

    if (
        "BB_UPPER" in plot_df
        and "BB_LOWER" in plot_df
        and plot_df["BB_UPPER"].notna().any()
        and plot_df["BB_LOWER"].notna().any()
    ):
        ax_price.fill_between(
            dates,
            plot_df["BB_LOWER"],
            plot_df["BB_UPPER"],
            color="#94a3b8",
            alpha=0.12,
            label="Bollinger (20,2)",
        )

    ax_price.axhline(
        analysis.support_20,
        color="#22c55e",
        linestyle=":",
        linewidth=1.0,
        alpha=0.85,
        label=f"Support ({analysis.support_20:,.0f})",
    )
    ax_price.axhline(
        analysis.resistance_20,
        color="#ef4444",
        linestyle=":",
        linewidth=1.0,
        alpha=0.85,
        label=f"Resistance ({analysis.resistance_20:,.0f})",
    )
    if analysis.target_price > 0 and analysis.stop_loss > 0:
        ax_price.axhline(
            analysis.target_price,
            color="#34d399",
            linestyle="--",
            linewidth=0.9,
            alpha=0.65,
            label=f"TP ({analysis.target_price:,.0f})",
        )
        ax_price.axhline(
            analysis.stop_loss,
            color="#f87171",
            linestyle="--",
            linewidth=0.9,
            alpha=0.65,
            label=f"SL ({analysis.stop_loss:,.0f})",
        )

    sign = "+" if analysis.change >= 0 else ""
    title = (
        f"{analysis.display_symbol} ({analysis.company_name}) | "
        f"{analysis.last_price:,.0f} ({sign}{analysis.change_pct:.2f}%) | "
        f"{analysis.recommendation}"
    )
    ax_price.set_title(title, color=text_color, fontsize=11, fontweight="bold", pad=10)
    ax_price.legend(
        loc="upper left",
        ncol=2,
        fontsize=7.2,
        facecolor=bg_color,
        edgecolor=grid_color,
        labelcolor=text_color,
    )

    # Volume subplot (green for up day, red for down day)
    if "Volume" in plot_df:
        close_vals = plot_df["Close"].astype(float)
        open_vals = plot_df["Open"].astype(float) if "Open" in plot_df else close_vals
        vol_colors = ["#22c55e" if c >= o else "#ef4444" for c, o in zip(close_vals, open_vals)]
        ax_vol.bar(dates, plot_df["Volume"], color=vol_colors, alpha=0.72, width=0.7)
        if "VOL_SMA_20" in plot_df and plot_df["VOL_SMA_20"].notna().any():
            ax_vol.plot(dates, plot_df["VOL_SMA_20"], color="#38bdf8", linewidth=1.0, label="Vol SMA20")
            ax_vol.legend(loc="upper left", fontsize=7.0, facecolor=bg_color, edgecolor=grid_color, labelcolor=text_color)
    ax_vol.set_ylabel("Volume", color=text_color, fontsize=8)

    # RSI subplot
    if "RSI_14" in plot_df and plot_df["RSI_14"].notna().any():
        ax_rsi.plot(dates, plot_df["RSI_14"], color="#c084fc", linewidth=1.4, label="RSI (14)")
    ax_rsi.axhline(70, color="#ef4444", linestyle="--", linewidth=0.9, alpha=0.8)
    ax_rsi.axhline(30, color="#22c55e", linestyle="--", linewidth=0.9, alpha=0.8)
    ax_rsi.set_ylim(0, 100)
    ax_rsi.set_ylabel("RSI", color=text_color, fontsize=8)
    ax_rsi.legend(loc="upper left", fontsize=7.2, facecolor=bg_color, edgecolor=grid_color, labelcolor=text_color)

    ax_rsi.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    fig.autofmt_xdate()
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=140, facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf
