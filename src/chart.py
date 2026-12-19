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

    fig, (ax_price, ax_rsi) = plt.subplots(
        2,
        1,
        figsize=(10, 6),
        gridspec_kw={"height_ratios": [3, 1.2]},
        sharex=True,
    )

    bg_color = "#1e1f22"
    panel_color = "#2b2d31"
    text_color = "#e5e7eb"
    grid_color = "#3f4147"

    fig.patch.set_facecolor(bg_color)
    for ax in (ax_price, ax_rsi):
        ax.set_facecolor(panel_color)
        ax.tick_params(colors=text_color, labelsize=8)
        ax.grid(color=grid_color, linestyle="--", linewidth=0.5, alpha=0.6)
        for spine in ax.spines.values():
            spine.set_color(grid_color)

    # Price & Moving Averages
    ax_price.plot(dates, plot_df["Close"], color="#60a5fa", linewidth=1.8, label="Close")
    if "SMA_20" in plot_df and plot_df["SMA_20"].notna().any():
        ax_price.plot(dates, plot_df["SMA_20"], color="#facc15", linewidth=1.1, label="SMA 20")
    if "SMA_50" in plot_df and plot_df["SMA_50"].notna().any():
        ax_price.plot(dates, plot_df["SMA_50"], color="#f97316", linewidth=1.1, label="SMA 50")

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
        alpha=0.8,
        label=f"Support ({analysis.support_20:,.0f})",
    )
    ax_price.axhline(
        analysis.resistance_20,
        color="#ef4444",
        linestyle=":",
        linewidth=1.0,
        alpha=0.8,
        label=f"Resistance ({analysis.resistance_20:,.0f})",
    )

    sign = "+" if analysis.change >= 0 else ""
    title = (
        f"{analysis.display_symbol} ({analysis.company_name}) | "
        f"{analysis.last_price:,.0f} ({sign}{analysis.change_pct:.2f}%) | "
        f"{analysis.recommendation}"
    )
    ax_price.set_title(title, color=text_color, fontsize=11, fontweight="bold", pad=10)
    ax_price.legend(loc="upper left", fontsize=7.5, facecolor=bg_color, edgecolor=grid_color, labelcolor=text_color)

    # RSI subplot
    if "RSI_14" in plot_df and plot_df["RSI_14"].notna().any():
        ax_rsi.plot(dates, plot_df["RSI_14"], color="#c084fc", linewidth=1.4, label="RSI (14)")
    ax_rsi.axhline(70, color="#ef4444", linestyle="--", linewidth=0.9, alpha=0.8)
    ax_rsi.axhline(30, color="#22c55e", linestyle="--", linewidth=0.9, alpha=0.8)
    ax_rsi.set_ylim(0, 100)
    ax_rsi.set_ylabel("RSI", color=text_color, fontsize=8)
    ax_rsi.legend(loc="upper left", fontsize=7.5, facecolor=bg_color, edgecolor=grid_color, labelcolor=text_color)

    ax_rsi.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    fig.autofmt_xdate()
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, facecolor=bg_color)
    plt.close(fig)
    buf.seek(0)
    return buf
