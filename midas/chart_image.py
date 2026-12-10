"""Draws a candlestick chart with the trade levels marked (entry zone, stop loss, TP1, TP2)."""
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

import charts  # noqa: E402

BG, FG, GRID = "#0f1117", "#d7dae0", "#232734"
UP, DOWN = "#26a69a", "#ef5350"


def draw(cs: list[dict], sig: dict, title: str) -> bytes:
    cs = cs[-90:]
    fig, ax = plt.subplots(figsize=(9, 5), dpi=130)
    fig.patch.set_facecolor(BG); ax.set_facecolor(BG)
    closes = [c["c"] for c in cs]
    for i, c in enumerate(cs):
        col = UP if c["c"] >= c["o"] else DOWN
        ax.plot([i, i], [c["l"], c["h"]], color=col, linewidth=0.8)
        lo, hi = sorted([c["o"], c["c"]])
        ax.add_patch(Rectangle((i - 0.35, lo), 0.7, max(hi - lo, (c["h"] - c["l"]) * 0.02), color=col))
    e20, e50 = charts.ema(closes, 20), charts.ema(closes, 50)
    ax.plot(range(len(cs)), e20, color="#f0b90b", linewidth=1, label="EMA20")
    ax.plot(range(len(cs)), e50, color="#7e57c2", linewidth=1, label="EMA50")

    n = len(cs)
    if sig.get("direction") in ("LONG", "SHORT"):
        ax.axhspan(sig["entry_low"], sig["entry_high"], color="#2962ff", alpha=0.25)
        levels = [(sig["stop_loss"], "SL", DOWN), (sig["tp1"], "TP1", UP), (sig["tp2"], "TP2", UP),
                  ((sig["entry_low"] + sig["entry_high"]) / 2, "ENTRY", "#5c8dff")]
        for y, lab, col in levels:
            ax.axhline(y, color=col, linewidth=1.2, linestyle="--" if lab != "ENTRY" else "-")
            ax.text(n + 0.5, y, f"{lab} {y:.6g}", color=col, va="center", fontsize=8, fontweight="bold",
                    bbox={"facecolor": BG, "edgecolor": col, "boxstyle": "round,pad=0.25", "linewidth": 0.8},
                    zorder=5)
        lo_all = min(min(c["l"] for c in cs), sig["stop_loss"], sig["tp2"])
        hi_all = max(max(c["h"] for c in cs), sig["stop_loss"], sig["tp2"])
        pad = (hi_all - lo_all) * 0.05
        ax.set_ylim(lo_all - pad, hi_all + pad)

    ax.set_xlim(-1, n + 14)
    ax.set_title(title, color=FG, fontsize=11, loc="left")
    ax.tick_params(colors=FG, labelsize=8)
    ax.set_xticks([])
    for sp in ax.spines.values():
        sp.set_color(GRID)
    ax.grid(color=GRID, linewidth=0.5)
    ax.legend(loc="upper left", facecolor=BG, edgecolor=GRID, labelcolor=FG, fontsize=8)
    fig.text(0.99, 0.01, "Midas", color="#555b6e", ha="right", fontsize=8)
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", facecolor=BG)
    plt.close(fig)
    return buf.getvalue()


async def for_signal(sig: dict) -> bytes | None:
    if sig.get("direction") not in ("LONG", "SHORT"):
        return None
    tf = "15m" if sig.get("mode") == "day" else "1h"
    try:
        cs = await charts.candles(charts.parse_symbol(sig["symbol"]), tf, 200)
    except charts.ChartError:
        return None
    return draw(cs, sig, f"{sig['symbol']} {sig['direction']} · {tf}")
