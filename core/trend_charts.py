"""
core/trend_charts.py
--------------------
EWMA / CUSUM charts: Plotly for the Streamlit page, Matplotlib PNG for the
PDF. Input is a `TrendSummary` from core/trend_monitor.py plus the dates
of each point.
"""

from io import BytesIO
from typing import List

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.trend_monitor import TrendSummary

C_LINE = "#1f4e79"
C_LIMIT = "#c62828"
C_PLUS = "#e67e22"
C_MINUS = "#1976d2"


def _labels(dates: List[str]) -> List[str]:
    return [f"{i + 1}: {d}" for i, d in enumerate(dates)]


def build_trend_plotly(summary: TrendSummary, dates: List[str], title: str) -> go.Figure:
    x = _labels(dates)
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
                        subplot_titles=("EWMA of Z-scores (λ=0.2, L=3)",
                                        f"CUSUM (k=0.5, h={summary.cusum.h:g})"))
    e, c = summary.ewma, summary.cusum
    fig.add_trace(go.Scatter(x=x, y=e.values, mode="lines+markers", name="EWMA",
                             line=dict(color=C_LINE)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=e.ucl, mode="lines", name="UCL",
                             line=dict(color=C_LIMIT, dash="dot")), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=e.lcl, mode="lines", name="LCL",
                             line=dict(color=C_LIMIT, dash="dot")), row=1, col=1)
    fig.add_hline(y=0, line_color="gray", line_width=1, row=1, col=1)

    fig.add_trace(go.Scatter(x=x, y=c.c_plus, mode="lines+markers", name="C+ (high)",
                             line=dict(color=C_PLUS)), row=2, col=1)
    fig.add_trace(go.Scatter(x=x, y=c.c_minus, mode="lines+markers", name="C− (low)",
                             line=dict(color=C_MINUS)), row=2, col=1)
    fig.add_hline(y=c.h, line_color=C_LIMIT, line_dash="dot", row=2, col=1,
                  annotation_text="h", annotation_position="right")

    fig.update_layout(title=title, height=560, margin=dict(l=40, r=60, t=70, b=90),
                      legend=dict(orientation="h", y=-0.18))
    fig.update_xaxes(tickangle=-45, row=2, col=1)
    return fig


def build_trend_matplotlib(summary: TrendSummary, dates: List[str], title: str) -> bytes:
    e, c = summary.ewma, summary.cusum
    idx = list(range(1, len(e.values) + 1))
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 5.2), sharex=True)
    ax1.plot(idx, e.values, "-o", color=C_LINE, ms=3.5, label="EWMA")
    ax1.plot(idx, e.ucl, ":", color=C_LIMIT, label="Limits")
    ax1.plot(idx, e.lcl, ":", color=C_LIMIT)
    ax1.axhline(0, color="gray", lw=0.8)
    ax1.set_title(f"{title} — EWMA (λ=0.2, L=3)", fontsize=9)
    ax1.legend(fontsize=7, loc="upper left")
    ax2.plot(idx, c.c_plus, "-o", color=C_PLUS, ms=3.5, label="C+ (high)")
    ax2.plot(idx, c.c_minus, "-o", color=C_MINUS, ms=3.5, label="C- (low)")
    ax2.axhline(c.h, color=C_LIMIT, ls=":", label=f"h = {c.h:g}")
    ax2.set_title("CUSUM (k=0.5)", fontsize=9)
    ax2.legend(fontsize=7, loc="upper left")
    step = max(1, len(idx) // 12)
    ax2.set_xticks(idx[::step])
    ax2.set_xticklabels([dates[i - 1] for i in idx[::step]], rotation=45, ha="right", fontsize=7)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()
