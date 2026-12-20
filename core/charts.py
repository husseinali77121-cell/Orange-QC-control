"""
core/charts.py
---------------
Levey-Jennings chart builders.

- `build_lj_plotly(...)`  -> interactive chart for the Streamlit page
- `build_lj_matplotlib(...)` -> static PNG bytes, used when embedding the
  chart into the PDF report (fpdf2 needs a raster image, not a live widget)

Both take the same shape of input: a list of dicts with
  {date, run_number, result, z, status, rule_names}
already computed by the Westgard engine / calling page, plus mean/sd for
the axis bands.
"""

from io import BytesIO
from typing import List, Dict, Any

import plotly.graph_objects as go
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# Small white plate behind the ±SD band labels so the dotted reference line
# does not run through the text.
_LABEL_BOX = dict(boxstyle="square,pad=0.12", facecolor="white", edgecolor="none", alpha=0.75)

STATUS_COLORS = {
    "in_control": "#2e7d32",   # green
    "warning": "#f9a825",      # amber
    "reject": "#c62828",       # red
}


def _x_labels(points: List[Dict[str, Any]]) -> List[str]:
    return [f"{p['date']} (run {p['run_number']})" for p in points]


def build_lj_plotly(points: List[Dict[str, Any]], mean: float, sd: float, title: str) -> go.Figure:
    x = _x_labels(points)
    y = [p["result"] for p in points]
    colors = [STATUS_COLORS.get(p["status"], "#1976d2") for p in points]
    hover = [
        f"{p['date']} run {p['run_number']}<br>Result: {p['result']}<br>"
        f"Z: {p['z']:.2f}<br>Status: {p['status'].upper()}"
        + (f"<br>Rules: {', '.join(p['rule_names'])}" if p.get("rule_names") else "")
        for p in points
    ]

    fig = go.Figure()

    # SD bands
    band_specs = [(3, "rgba(198,40,40,0.06)"), (2, "rgba(249,168,37,0.08)"), (1, "rgba(46,125,50,0.06)")]
    for n, color in band_specs:
        fig.add_hrect(y0=mean - n * sd, y1=mean + n * sd, fillcolor=color, line_width=0)

    for n in (1, 2, 3):
        fig.add_hline(y=mean + n * sd, line_dash="dot", line_color="gray", opacity=0.5,
                       annotation_text=f"+{n}SD", annotation_position="right")
        fig.add_hline(y=mean - n * sd, line_dash="dot", line_color="gray", opacity=0.5,
                       annotation_text=f"-{n}SD", annotation_position="right")
    fig.add_hline(y=mean, line_color="black", line_width=1.5,
                  annotation_text="Mean", annotation_position="right")

    fig.add_trace(go.Scatter(
        x=x, y=y, mode="lines+markers",
        marker=dict(color=colors, size=10, line=dict(width=1, color="white")),
        line=dict(color="rgba(100,100,100,0.4)"),
        hovertext=hover, hoverinfo="text",
        name="QC result",
    ))

    # annotate rejects/warnings with the rule code
    for p, label in zip(points, x):
        if p["status"] in ("reject", "warning") and p.get("rule_names"):
            fig.add_annotation(
                x=label, y=p["result"],
                text="/".join(p["rule_names"]),
                showarrow=True, arrowhead=1, yshift=18,
                font=dict(color=STATUS_COLORS[p["status"]], size=11),
            )

    fig.update_layout(
        title=title,
        xaxis_title="Run",
        yaxis_title="Result",
        showlegend=False,
        height=460,
        margin=dict(l=40, r=80, t=60, b=80),
        xaxis=dict(tickangle=-45),
    )
    return fig


def build_lj_plotly_zscore(points: List[Dict[str, Any]], title: str) -> go.Figure:
    """
    Standardized Levey-Jennings: plots Z-SCORE instead of raw result, so
    the ±1/2/3 SD bands sit at fixed y=±1/±2/±3 no matter what. This is
    the right way to show a range that spans more than one control lot —
    raw-unit charts silently mix two different reference scales (e.g.
    Lot A mean 100/SD 3, Lot B mean 110/SD 4) on one axis, which is
    misleading. Each point's z was computed against ITS OWN lot's mean/SD
    at entry time, so this view is always lot-correct.
    """
    x = _x_labels(points)
    y = [p["z"] for p in points]
    colors = [STATUS_COLORS.get(p["status"], "#1976d2") for p in points]
    hover = [
        f"{p['date']} run {p['run_number']}<br>Result: {p['result']}<br>"
        f"Z: {p['z']:.2f}<br>Status: {p['status'].upper()}"
        + (f"<br>Rules: {', '.join(p['rule_names'])}" if p.get("rule_names") else "")
        for p in points
    ]

    fig = go.Figure()

    band_specs = [(3, "rgba(198,40,40,0.06)"), (2, "rgba(249,168,37,0.08)"), (1, "rgba(46,125,50,0.06)")]
    for n, color in band_specs:
        fig.add_hrect(y0=-n, y1=n, fillcolor=color, line_width=0)
    for n in (1, 2, 3):
        fig.add_hline(y=n, line_dash="dot", line_color="gray", opacity=0.5,
                       annotation_text=f"+{n}SD", annotation_position="right")
        fig.add_hline(y=-n, line_dash="dot", line_color="gray", opacity=0.5,
                       annotation_text=f"-{n}SD", annotation_position="right")
    fig.add_hline(y=0, line_color="black", line_width=1.5,
                  annotation_text="Mean", annotation_position="right")

    fig.add_trace(go.Scatter(
        x=x, y=y, mode="lines+markers",
        marker=dict(color=colors, size=10, line=dict(width=1, color="white")),
        line=dict(color="rgba(100,100,100,0.4)"),
        hovertext=hover, hoverinfo="text",
        name="QC result (Z)",
    ))

    for p, label in zip(points, x):
        if p["status"] in ("reject", "warning") and p.get("rule_names"):
            fig.add_annotation(
                x=label, y=p["z"],
                text="/".join(p["rule_names"]),
                showarrow=True, arrowhead=1, yshift=18,
                font=dict(color=STATUS_COLORS[p["status"]], size=11),
            )

    fig.update_layout(
        title=title + " (standardized Z-score)",
        xaxis_title="Run",
        yaxis_title="Z-score (SD units)",
        yaxis=dict(range=[-4, 4]),
        showlegend=False,
        height=460,
        margin=dict(l=40, r=80, t=60, b=80),
        xaxis=dict(tickangle=-45),
    )
    return fig


def build_lj_matplotlib(points: List[Dict[str, Any]], mean: float, sd: float, title: str) -> bytes:
    x = list(range(len(points)))
    y = [p["result"] for p in points]
    colors = [STATUS_COLORS.get(p["status"], "#1976d2") for p in points]
    labels = _x_labels(points)

    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=150)

    for n, alpha in ((3, 0.05), (2, 0.08), (1, 0.05)):
        ax.axhspan(mean - n * sd, mean + n * sd, color="gray", alpha=alpha)
    # Band labels sit just INSIDE the axes (x in axes fraction, y in data
    # units). They used to be placed at x = len(x) - 0.5, i.e. on/past the
    # right edge, so the PDF cropped them ("+3SD" printed as "3SD", "Mean"
    # half cut) — the label was unreadable exactly where the reader needs it.
    ytrans = ax.get_yaxis_transform()
    for n in (1, 2, 3):
        ax.axhline(mean + n * sd, color="gray", linestyle=":", linewidth=0.8)
        ax.axhline(mean - n * sd, color="gray", linestyle=":", linewidth=0.8)
        ax.text(0.995, mean + n * sd, f"+{n}SD", transform=ytrans, fontsize=7,
                va="bottom", ha="right", color="gray", bbox=_LABEL_BOX)
        ax.text(0.995, mean - n * sd, f"-{n}SD", transform=ytrans, fontsize=7,
                va="top", ha="right", color="gray", bbox=_LABEL_BOX)
    ax.axhline(mean, color="black", linewidth=1.2)
    ax.text(0.995, mean, "Mean", transform=ytrans, fontsize=7, va="bottom", ha="right",
            bbox=_LABEL_BOX)

    ax.plot(x, y, color="#999999", linewidth=0.8, zorder=1)
    ax.scatter(x, y, c=colors, s=45, zorder=2, edgecolors="white", linewidths=0.6)

    for xi, p in zip(x, points):
        if p["status"] in ("reject", "warning") and p.get("rule_names"):
            ax.annotate("/".join(p["rule_names"]), (xi, p["result"]),
                        textcoords="offset points", xytext=(0, 8),
                        fontsize=6.5, color=STATUS_COLORS[p["status"]], ha="center")

    ax.set_title(title, fontsize=11)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=6.5)
    ax.set_ylabel("Result")
    fig.tight_layout()

    buf = BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def build_lj_matplotlib_zscore(points: List[Dict[str, Any]], title: str) -> bytes:
    """Static PNG version of the standardized Z-score chart, for embedding
    in the PDF report — see build_lj_plotly_zscore for why this exists."""
    x = list(range(len(points)))
    y = [p["z"] for p in points]
    colors = [STATUS_COLORS.get(p["status"], "#1976d2") for p in points]
    labels = _x_labels(points)

    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=150)

    for n, alpha in ((3, 0.05), (2, 0.08), (1, 0.05)):
        ax.axhspan(-n, n, color="gray", alpha=alpha)
    ytrans = ax.get_yaxis_transform()   # labels inside the axes (see build_lj_matplotlib)
    for n in (1, 2, 3):
        ax.axhline(n, color="gray", linestyle=":", linewidth=0.8)
        ax.axhline(-n, color="gray", linestyle=":", linewidth=0.8)
        ax.text(0.995, n, f"+{n}SD", transform=ytrans, fontsize=7, va="bottom",
                ha="right", color="gray", bbox=_LABEL_BOX)
        ax.text(0.995, -n, f"-{n}SD", transform=ytrans, fontsize=7, va="top",
                ha="right", color="gray", bbox=_LABEL_BOX)
    ax.axhline(0, color="black", linewidth=1.2)
    ax.text(0.995, 0, "Mean", transform=ytrans, fontsize=7, va="bottom", ha="right",
            bbox=_LABEL_BOX)

    ax.plot(x, y, color="#999999", linewidth=0.8, zorder=1)
    ax.scatter(x, y, c=colors, s=45, zorder=2, edgecolors="white", linewidths=0.6)

    for xi, p in zip(x, points):
        if p["status"] in ("reject", "warning") and p.get("rule_names"):
            ax.annotate("/".join(p["rule_names"]), (xi, p["z"]),
                        textcoords="offset points", xytext=(0, 8),
                        fontsize=6.5, color=STATUS_COLORS[p["status"]], ha="center")

    ax.set_ylim(-4, 4)
    ax.set_title(title + " (standardized Z-score)", fontsize=11)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=6.5)
    ax.set_ylabel("Z-score (SD units)")
    fig.tight_layout()

    buf = BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return buf.read()
