"""
core/charts.py
---------------
Levey-Jennings chart builders.

- `build_lj_plotly(...)`  -> interactive chart for the Streamlit page
- `build_lj_matplotlib(...)` -> static PNG bytes, used when embedding the
  chart into the PDF report (fpdf2 needs a raster image, not a live widget)

Both take the same shape of input: a list of dicts with
  {date, run_number, result, z, status, rule_names}
already computed by the Westgard engine / calling page, and optionally
  {mean, sd, lot, restart}
the lot each result was judged on, and a corrective action done before it
(core/run_assembly.chart_points builds them from saved records).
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

Z_VIEW = 4.0           # the Z chart shows ±4SD...
Z_VIEW_MAX = 6.0       # ...and grows up to ±6SD for a result that lies further out

STATUS_COLORS = {
    "in_control": "#2e7d32",   # green
    "warning": "#f9a825",      # amber
    "reject": "#c62828",       # red
}


def _x_labels(points: List[Dict[str, Any]]) -> List[str]:
    return [f"{p['date']} (run {p['run_number']})" for p in points]


def z_view(points: List[Dict[str, Any]]) -> float:
    """Half-height of the standardized chart. It was fixed at ±4, so the worst results (a wrong
    control in the cup: +7SD) were the ones that did not show."""
    furthest = max((abs(p["z"]) for p in points), default=0)
    return Z_VIEW if furthest <= Z_VIEW - 0.25 else Z_VIEW_MAX


def _z_place(z: float, view: float) -> float:
    """Where to draw a point: one past the edge sits ON the edge, as a triangle with its Z written."""
    edge = view - 0.25
    return max(-edge, min(edge, z))


def _off_view(z: float, view: float) -> bool:
    return abs(z) > view - 0.25


def _label(p: Dict[str, Any], view: float = 0) -> str:
    far = [f"{p['z']:+.1f}SD"] if view and _off_view(p["z"], view) else []
    rules = p.get("rule_names") or []
    return "/".join(far + (rules if p["status"] in ("reject", "warning") else []))


def lot_segments(points: List[Dict[str, Any]], mean: float, sd: float) -> List[Dict[str, Any]]:
    """Stretches of neighbouring points that share one lot: {"i", "j", "mean", "sd", "lot"}.
    Points without their own mean/SD take the ones given."""
    out: List[Dict[str, Any]] = []
    for k, p in enumerate(points):
        own = (p.get("mean", mean), p.get("sd", sd), p.get("lot", ""))
        if out and (out[-1]["mean"], out[-1]["sd"], out[-1]["lot"]) == own:
            out[-1]["j"] = k
        else:
            out.append({"i": k, "j": k, "mean": own[0], "sd": own[1], "lot": own[2]})
    return out


def _series_marks(points: List[Dict[str, Any]], mean: float = 0, sd: float = 1) -> List[tuple]:
    """(position, text) of the vertical lines: a lot change, or a corrective action."""
    marks = {s["i"]: f"lot {s['lot'] or 'N/A'}" for s in lot_segments(points, mean, sd)[1:]}
    for k, p in enumerate(points):
        if p.get("restart"):
            marks[k] = (marks[k] + " · " if k in marks else "") + p["restart"]
    return sorted(marks.items())


def _hover(p: Dict[str, Any]) -> str:
    return (f"{p['date']} run {p['run_number']}<br>Result: {p['result']}<br>"
            f"Z: {p['z']:.2f}<br>Status: {p['status'].upper()}"
            + (f"<br>Lot {p['lot'] or 'N/A'}: {p['mean']:g} ± {p['sd']:g}" if "mean" in p else "")
            + (f"<br>Rules: {', '.join(p['rule_names'])}" if p.get("rule_names") else "")
            + (f"<br>{p['restart']}" if p.get("restart") else ""))


def _plotly(points, segments, y, title: str, yaxis: Dict[str, Any], view: float = 0) -> go.Figure:
    """One Levey-Jennings figure: each segment draws its own mean and SD bands."""
    fig = go.Figure()
    band_specs = [(3, "rgba(198,40,40,0.06)"), (2, "rgba(249,168,37,0.08)"), (1, "rgba(46,125,50,0.06)")]
    last = len(points) - 1
    for seg in segments:
        # numbers on a category axis are positions: 0 is the first run
        x0 = seg["i"] - 0.5
        x1 = seg["j"] + (0.5 if seg["j"] < last else 0.8)
        m, sd = seg["mean"], seg["sd"]
        for n, color in band_specs:
            fig.add_shape(type="rect", xref="x", x0=x0, x1=x1, y0=m - n * sd, y1=m + n * sd,
                          fillcolor=color, line_width=0, layer="below")
        for n in (3, 2, 1, 0, -1, -2, -3):
            fig.add_shape(type="line", xref="x", x0=x0, x1=x1, y0=m + n * sd, y1=m + n * sd, layer="below",
                          line=dict(color="gray", width=1, dash="dot") if n else dict(color="black", width=1.5),
                          opacity=0.5 if n else 1)
            if seg["j"] == last:
                fig.add_annotation(xref="paper", x=1, xanchor="left", y=m + n * sd, showarrow=False,
                                   text=f"{n:+d}SD" if n else "Mean", font=dict(size=11))
    for k, text in _series_marks(points):
        fig.add_shape(type="line", xref="x", yref="paper", x0=k - 0.5, x1=k - 0.5, y0=0, y1=1,
                      line=dict(color="#1976d2", width=1.2, dash="dash"))
        fig.add_annotation(xref="x", yref="paper", x=k - 0.5, y=1.0, yanchor="bottom", xanchor="left",
                           text=text, showarrow=False, font=dict(size=10, color="#1976d2"))

    x = _x_labels(points)
    fig.add_trace(go.Scatter(
        x=x, y=y, mode="lines+markers",
        marker=dict(color=[STATUS_COLORS.get(p["status"], "#1976d2") for p in points], size=10,
                    line=dict(width=1, color="white"),
                    symbol=[("triangle-up" if p["z"] > 0 else "triangle-down")
                            if view and _off_view(p["z"], view) else "circle" for p in points]),
        line=dict(color="rgba(100,100,100,0.4)"),
        hovertext=[_hover(p) for p in points], hoverinfo="text", name="QC result",
    ))
    for p, label, height in zip(points, x, y):
        if _label(p, view):
            low = bool(view) and height > view - 1       # near the top edge the text goes below the point
            fig.add_annotation(x=label, y=height, text=_label(p, view), showarrow=True, arrowhead=1,
                               ay=28 if low else -28,
                               font=dict(color=STATUS_COLORS.get(p["status"], "#1976d2"), size=11))
    fig.update_layout(
        title=title, xaxis_title="Run", yaxis=yaxis, showlegend=False, height=460,
        margin=dict(l=40, r=80, t=70, b=80),
        xaxis=dict(tickangle=-45, type="category", range=[-0.5, last + 0.8]),
    )
    return fig


def build_lj_plotly(points: List[Dict[str, Any]], mean: float, sd: float, title: str) -> go.Figure:
    """Raw results. Each lot is drawn over its own mean and SD; `mean`/`sd` are for points
    that do not carry their own."""
    return _plotly(points, lot_segments(points, mean, sd), [p["result"] for p in points], title,
                   dict(title="Result"))


def build_lj_plotly_zscore(points: List[Dict[str, Any]], title: str) -> go.Figure:
    """
    Standardized Levey-Jennings: plots Z-SCORE instead of raw result, so
    the ±1/2/3 SD bands sit at fixed y=±1/±2/±3 no matter what. Each point's
    z was computed against ITS OWN lot's mean/SD at entry time, so this view
    is always lot-correct.
    """
    view = z_view(points)
    whole = [{"i": 0, "j": len(points) - 1, "mean": 0.0, "sd": 1.0, "lot": ""}]
    return _plotly(points, whole, [_z_place(p["z"], view) for p in points],
                   title + " (standardized Z-score)", dict(title="Z-score (SD units)", range=[-view, view]), view)


def _matplotlib(points, segments, y, title: str, ylabel: str, view: float = 0) -> bytes:
    x = list(range(len(points)))
    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=150)
    # Band labels sit just INSIDE the axes (x in axes fraction, y in data
    # units). They used to be placed at x = len(x) - 0.5, i.e. on/past the
    # right edge, so the PDF cropped them ("+3SD" printed as "3SD", "Mean"
    # half cut) — the label was unreadable exactly where the reader needs it.
    ytrans = ax.get_yaxis_transform()
    last = len(points) - 1
    pad = max(0.6, 0.07 * len(points))              # room for the labels, clear of the last point
    for seg in segments:
        x0, x1 = seg["i"] - 0.5, seg["j"] + (0.5 if seg["j"] < last else pad)
        m, sd = seg["mean"], seg["sd"]
        for n, alpha in ((3, 0.05), (2, 0.08), (1, 0.05)):
            ax.fill_between([x0, x1], m - n * sd, m + n * sd, color="gray", alpha=alpha, linewidth=0)
        for n in (3, 2, 1, -1, -2, -3):
            ax.plot([x0, x1], [m + n * sd] * 2, color="gray", linestyle=":", linewidth=0.8, zorder=1)
        ax.plot([x0, x1], [m, m], color="black", linewidth=1.2, zorder=1)
        if seg["j"] == last:
            for n in (3, 2, 1, 0, -1, -2, -3):
                ax.text(0.995, m + n * sd, f"{n:+d}SD" if n else "Mean", transform=ytrans, fontsize=7,
                        va="top" if n < 0 else "bottom", ha="right", color="gray" if n else "black",
                        bbox=_LABEL_BOX)
    for k, text in _series_marks(points):
        ax.axvline(k - 0.5, color="#1976d2", linestyle="--", linewidth=0.9)
        ax.text(k - 0.45, 1.005, text, transform=ax.get_xaxis_transform(), fontsize=6.5,
                color="#1976d2", va="bottom", ha="left")

    ax.plot(x, y, color="#999999", linewidth=0.8, zorder=2)
    for marker, chosen in (("o", [k for k, p in enumerate(points) if not (view and _off_view(p["z"], view))]),
                           ("^", [k for k, p in enumerate(points) if view and _off_view(p["z"], view) and p["z"] > 0]),
                           ("v", [k for k, p in enumerate(points) if view and _off_view(p["z"], view) and p["z"] < 0])):
        if chosen:
            ax.scatter([x[k] for k in chosen], [y[k] for k in chosen], marker=marker, s=45, zorder=3,
                       c=[STATUS_COLORS.get(points[k]["status"], "#1976d2") for k in chosen],
                       edgecolors="white", linewidths=0.6)
    for xi, p, height in zip(x, points, y):
        if _label(p, view):
            low = bool(view) and height > view - 1
            ax.annotate(_label(p, view), (xi, height), textcoords="offset points",
                        xytext=(0, -13 if low else 8), fontsize=6.5,
                        color=STATUS_COLORS.get(p["status"], "#1976d2"), ha="center",
                        bbox=_LABEL_BOX if low else None)

    if view:
        ax.set_ylim(-view, view)
    else:
        ax.margins(y=0.12)                  # keeps a rule name on the highest point off the lot names
    ax.set_xlim(-0.5, last + pad)
    ax.set_title(title, fontsize=11, pad=14 if _series_marks(points) else 6)
    ax.set_xticks(x)
    ax.set_xticklabels(_x_labels(points), rotation=45, ha="right", fontsize=6.5)
    ax.set_ylabel(ylabel)
    fig.tight_layout()

    buf = BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def build_lj_matplotlib(points: List[Dict[str, Any]], mean: float, sd: float, title: str) -> bytes:
    return _matplotlib(points, lot_segments(points, mean, sd), [p["result"] for p in points], title, "Result")


def build_lj_matplotlib_zscore(points: List[Dict[str, Any]], title: str) -> bytes:
    """Static PNG version of the standardized Z-score chart, for embedding
    in the PDF report — see build_lj_plotly_zscore for why this exists."""
    view = z_view(points)
    whole = [{"i": 0, "j": len(points) - 1, "mean": 0.0, "sd": 1.0, "lot": ""}]
    return _matplotlib(points, whole, [_z_place(p["z"], view) for p in points],
                       title + " (standardized Z-score)", "Z-score (SD units)", view)
