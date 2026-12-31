"""
core/pdf_report.py
--------------------
Generates a printable QC summary report (PDF) for a test + control level
over a date range: header/branding, control info, results table with
Z-scores and rule status, the Levey-Jennings chart, a violation summary,
and sign-off lines (Operator / Technical Director).

FONT / UNICODE HANDLING (fixed after review)
---------------------------------------------
The first version of this file used fpdf2's built-in "Helvetica" core
font, which only supports Latin-1/WinAnsi encoding. That crashed on:
  - the em-dash "—" used in the header ("... Report — Branch: ..."), and
  - the subscript-digit rule names ("1₂s", "2₂s", "10x̄", ...) that show
    up in the results table the moment any rule fires.
i.e. clicking "Generate PDF" could fail on almost any real report.

The fix is to embed a real Unicode TTF font (DejaVu Sans, bundled in
`assets/fonts/` — it ships with matplotlib so no network download was
needed) instead of only patching the specific characters that happened to
trigger the crash. DejaVu Sans covers Latin/Greek/Cyrillic + most
typographic punctuation + subscripts + combining marks, so rule names and
dashes render correctly and natively.

DejaVu Sans does NOT include Arabic glyphs. If `assets/fonts/*.ttf` is
ever missing (e.g. not copied into a deployment), or if a field contains
a script the embedded font can't render (Arabic names, emoji, etc.), a
sanitizer strips or transliterates the offending text so the PDF can
NEVER crash — worst case some text is simplified with a clear
[non-Latin text] marker, but the report always generates. Callers
(pages/5_Reports.py) proactively warn the user if this is likely to
happen, so it's not a silent surprise.

Known fpdf2 gotcha carried over from the Orange Price List project:
`multi_cell` moves the Y cursor in a way that can drift if you don't
reset X/Y afterwards — every multi_cell call below is followed by an
explicit `set_xy`/`ln` reset rather than relying on the implicit cursor
position.

Logo: if a file exists at ASSET_LOGO_PATH, it is embedded in the header.
Otherwise the header falls back to a plain text wordmark. Drop your saved
`Orange_Logo_transparent.png` into the `assets/` folder to enable it.
"""

import os
import tempfile
from contextlib import contextmanager
from typing import List, Dict, Any, Optional, Tuple, Union

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from core.date_utils import lab_now
from core.run_assembly import count_runs
from core.text_sanitize import sanitize_for_unicode_font, sanitize_for_core_font, has_non_latin_text  # noqa: F401

ASSET_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
ASSET_LOGO_PATH = os.path.join(ASSET_DIR, "Orange_Logo_transparent.png")
FONT_DIR = os.path.join(ASSET_DIR, "fonts")
FONT_REGULAR_PATH = os.path.join(FONT_DIR, "DejaVuSans.ttf")
FONT_BOLD_PATH = os.path.join(FONT_DIR, "DejaVuSans-Bold.ttf")


def _font_candidates() -> List[Tuple[str, str]]:
    """Where to look for the Unicode font, in order.

    1. assets/fonts/ — drop the two TTFs there to pin a specific version.
    2. matplotlib's bundled DejaVu Sans. matplotlib is already a hard
       dependency (the LJ charts use it), and it ships the same DejaVu
       Sans under its mpl-data folder, so a deployment does not depend on
       someone remembering to copy binary fonts into the repo.

    Before Dec 2026 only path 1 was tried, and assets/fonts/ is not in the
    repo — so every deployment silently fell back to Helvetica, where the
    em dash, "La Cité" and the subscript rule names (1₂s …) came out
    mangled ("-", "La Cite", "1-2s"). The README claimed the font was
    bundled; it never was.
    """
    candidates = [(FONT_REGULAR_PATH, FONT_BOLD_PATH)]
    try:
        import matplotlib
        ttf = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
        candidates.append((os.path.join(ttf, "DejaVuSans.ttf"),
                           os.path.join(ttf, "DejaVuSans-Bold.ttf")))
    except Exception:
        pass
    return candidates


STATUS_LABEL = {"in_control": "In control", "warning": "Warning", "reject": "REJECT"}
STATUS_RGB = {
    "in_control": (46, 125, 50),
    "warning": (249, 168, 37),
    "reject": (198, 40, 40),
}


class QCReportPDF(FPDF):
    def __init__(self, lab_name: str, branch: str, orientation: str = "P",
                 subtitle: str = "QC / Westgard Summary Report"):
        super().__init__(orientation=orientation, unit="mm", format="A4")
        self.lab_name = lab_name
        self.branch = branch
        self.subtitle = subtitle
        self.set_auto_page_break(auto=True, margin=18)

        self.unicode_font_available = False
        self.font_family = "Helvetica"
        self.font_path_used = ""
        for regular, bold in _font_candidates():
            try:
                if not (os.path.exists(regular) and os.path.exists(bold)):
                    continue
                self.add_font("DejaVu", "", regular)
                self.add_font("DejaVu", "B", bold)
                self.font_family = "DejaVu"
                self.unicode_font_available = True
                self.font_path_used = regular
                break
            except Exception:
                # Try the next candidate; worst case we fall back to the core
                # font + the stricter sanitizer. The report must still generate.
                self.font_family = "Helvetica"
                self.unicode_font_available = False
                self.font_path_used = ""

    def safe(self, text: Any) -> str:
        return sanitize_for_unicode_font(text) if self.unicode_font_available else sanitize_for_core_font(text)

    def sfont(self, style: str = "", size: float = 9):
        self.set_font(self.font_family, style, size)

    def header(self):
        y0 = self.get_y()
        if os.path.exists(ASSET_LOGO_PATH):
            self.image(ASSET_LOGO_PATH, x=10, y=8, w=32)
            self.set_xy(45, 10)
        else:
            self.set_xy(10, 10)
        self.sfont("B", 14)
        self.cell(0, 7, self.safe(self.lab_name), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_x(45 if os.path.exists(ASSET_LOGO_PATH) else 10)
        self.sfont("", 9)
        self.cell(0, 5, self.safe(f"{self.subtitle} — Branch: {self.branch}"),
                  new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_y(max(self.get_y(), y0 + 24))
        self.set_draw_color(230, 126, 34)
        self.set_line_width(0.6)
        self.line(10, self.get_y(), self.w - 10, self.get_y())
        self.ln(4)

    def footer(self):
        self.set_y(-15)
        self.sfont("", 7)
        self.set_text_color(120, 120, 120)
        self.cell(0, 6, self.safe(
            f"Generated {lab_now().strftime('%Y-%m-%d %H:%M')} — "
            f"Orange Lab BK-280 QC Program — Page {self.page_no()}"
        ), align="C")
        self.set_text_color(0, 0, 0)


@contextmanager
def _temp_png(png_bytes: bytes):
    """Unique temp file per chart.

    fpdf2 needs a real file path for `image()`. A fixed name under /tmp meant
    two people generating reports at the same moment could embed each
    other's chart (Streamlit runs every session in one process tree).
    """
    fd, path = tempfile.mkstemp(suffix=".png", prefix="orange_qc_chart_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(png_bytes)
        yield path
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _section_title(pdf: QCReportPDF, text: str):
    pdf.sfont("B", 11)
    pdf.set_fill_color(255, 237, 220)
    pdf.cell(0, 7, f"  {pdf.safe(text)}", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1)


def _kv_row(pdf: QCReportPDF, pairs: List[tuple]):
    pdf.sfont("", 9)
    col_w = 190 / len(pairs)
    for label, value in pairs:
        x, y = pdf.get_x(), pdf.get_y()
        pdf.sfont("B", 8.5)
        pdf.cell(col_w, 5, pdf.safe(label), new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.set_xy(x, y + 5)
        pdf.sfont("", 9)
        pdf.cell(col_w, 5, pdf.safe(value))
        pdf.set_xy(x + col_w, y)
    pdf.ln(11)


def _cv(lot: Dict[str, Any]) -> float:
    return round(lot["sd"] / lot["mean"] * 100, 2) if lot["mean"] else 0.0


def _lots_table(pdf: "QCReportPDF", lots: List[Dict[str, Any]]):
    headers = ["Lot", "Mean", "SD", "CV%", "Results from", "to", "Results"]
    widths = [48, 26, 22, 20, 28, 28, 18]
    pdf.sfont("B", 8)
    pdf.set_fill_color(245, 245, 245)
    for h, w in zip(headers, widths):
        pdf.cell(w, 6, pdf.safe(h), border=1, fill=True, align="C")
    pdf.ln()
    pdf.sfont("", 8)
    for lot in lots:
        for val, w in zip([lot["lot_number"] or "-", f"{lot['mean']:g}", f"{lot['sd']:g}", f"{_cv(lot):g}%",
                           lot["first"], lot["last"], str(lot["n"])], widths):
            pdf.cell(w, 6, pdf.safe(val), border=1, align="C")
        pdf.ln()
    pdf.ln(3)


def generate_qc_summary_pdf(
    lab_name: str,
    branch: str,
    test_name: str,
    unit: str,
    control_name: str,
    lots: List[Dict[str, Any]],
    date_range: str,
    records: List[Dict[str, Any]],
    chart_png_bytes: Optional[bytes],
    prepared_by: str,
    director_name: str,
    extended_rules_enabled: Union[bool, str],
) -> bytes:
    """
    lots: core.run_assembly.lots_used(records) — the lots these results were judged on, never
      the lot in force on the day of printing. One lot prints in the header; with more, each
      prints with its dates, and the log says where each one starts.
    records: list of dicts with keys
      date, run_number, result, z, status, rule_names(list[str]), and
      lot, mean, sd, restart (see core.run_assembly.chart_points)
    already sorted chronologically (oldest -> newest). `status` and
    `rule_names` MUST be the values that were actually persisted at QC
    entry time (source of truth) — this function does not re-derive a
    verdict, it only prints one that was already decided.
    """
    pdf = QCReportPDF(lab_name=lab_name, branch=branch)
    pdf.add_page()

    _section_title(pdf, f"{test_name} — {control_name}")
    if len(lots) == 1:
        lot = lots[0]
        _kv_row(pdf, [
            ("Unit", unit or "-"),
            ("Lot number", lot["lot_number"] or "-"),
            ("Mean", f"{lot['mean']:g}"),
            ("SD", f"{lot['sd']:g}"),
            ("CV%", f"{_cv(lot):g}%"),
        ])
    else:
        _kv_row(pdf, [("Unit", unit or "-"), ("Control lots in this period", str(len(lots)))])
        _lots_table(pdf, lots)
    for lot in lots:
        if lot.get("note"):
            pdf.sfont("", 8)
            pdf.multi_cell(0, 4.5, pdf.safe(f"Lot {lot['lot_number'] or '-'}, {lot['mean']:g} ± {lot['sd']:g}: {lot['note']}"),
                           new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1.5)
    _kv_row(pdf, [
        ("Date range", date_range),
        ("Total runs", str(len(records))),
        ("Extended rules", extended_rules_enabled if isinstance(extended_rules_enabled, str)
         else "ON (8x/9x/12x/7T)" if extended_rules_enabled else "OFF (standard multirule)"),
    ])

    n_reject = sum(1 for r in records if r["status"] == "reject")
    n_warn = sum(1 for r in records if r["status"] == "warning")
    n_ok = len(records) - n_reject - n_warn
    _section_title(pdf, "Summary")
    pdf.sfont("", 9.5)
    pdf.multi_cell(
        0, 5.5,
        pdf.safe(
            f"In control: {n_ok}    |    Warning (1-2s trigger only): {n_warn}    |    "
            f"Rejected runs: {n_reject}   ({(n_reject / len(records) * 100 if records else 0):.1f}% reject rate)"
        )
    )
    pdf.set_xy(10, pdf.get_y())
    pdf.ln(2)

    if chart_png_bytes:
        _section_title(pdf, "Levey-Jennings Chart")
        with _temp_png(chart_png_bytes) as chart_path:
            pdf.image(chart_path, x=10, w=190)
        pdf.ln(3)

    _section_title(pdf, "Results log")
    headers = ["Date", "Run", "Result", "Z-score", "Status", "Rule(s)"]
    widths = [26, 14, 22, 22, 26, 80]
    pdf.sfont("B", 8)
    pdf.set_fill_color(245, 245, 245)
    for h, w in zip(headers, widths):
        pdf.cell(w, 6, pdf.safe(h), border=1, fill=True, align="C")
    pdf.ln()

    pdf.sfont("", 8)
    lot_before = None
    for r in records:
        # where a series starts: the lot the results under this line were judged on, or the
        # corrective action that was done just before
        lines = []
        lot_here = (r.get("lot", ""), r.get("mean"), r.get("sd"))
        if len(lots) > 1 and lot_here != lot_before:
            lines.append(f"Lot {r['lot'] or '-'}: mean {r['mean']:g}, SD {r['sd']:g}")
        lot_before = lot_here
        if r.get("restart"):
            lines.append(f"Before this run: {r['restart']}")
        if lines:
            if pdf.get_y() > 255:
                pdf.add_page()
            pdf.sfont("B", 8)
            pdf.set_fill_color(232, 240, 250)
            pdf.cell(sum(widths), 6, pdf.safe("  " + "   |   ".join(lines)), border=1, fill=True)
            pdf.ln()
            pdf.sfont("", 8)
        rgb = STATUS_RGB.get(r["status"], (0, 0, 0))
        row = [
            r["date"], str(r["run_number"]), f"{r['result']:g}", f"{r['z']:.2f}",
            STATUS_LABEL.get(r["status"], r["status"]),
            ", ".join(r.get("rule_names", [])) or "-",
        ]
        if pdf.get_y() > 265:
            pdf.add_page()
            pdf.sfont("B", 8)
            pdf.set_fill_color(245, 245, 245)
            for h, w in zip(headers, widths):
                pdf.cell(w, 6, pdf.safe(h), border=1, fill=True, align="C")
            pdf.ln()
            pdf.sfont("", 8)
        for i, (val, w) in enumerate(zip(row, widths)):
            if i == 4:
                pdf.set_text_color(*rgb)
            pdf.cell(w, 6, pdf.safe(val), border=1, align="C" if i != 5 else "L")
            pdf.set_text_color(0, 0, 0)
        pdf.ln()

    pdf.ln(8)
    _section_title(pdf, "Sign-off")
    y = pdf.get_y()
    pdf.sfont("", 9)
    pdf.set_xy(10, y)
    pdf.cell(90, 5, pdf.safe(f"Prepared by: {prepared_by}"))
    pdf.set_xy(110, y)
    pdf.cell(90, 5, pdf.safe(f"Reviewed & approved by: {director_name}"))
    pdf.set_xy(10, y + 14)
    pdf.cell(90, 0, "", border="T")
    pdf.set_xy(110, y + 14)
    pdf.cell(90, 0, "", border="T")
    pdf.set_xy(10, y + 15)
    pdf.sfont("", 7.5)
    pdf.cell(90, 5, "Signature / Date")
    pdf.set_xy(110, y + 15)
    pdf.cell(90, 5, "Signature / Date (Laboratory Director)")

    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# Monthly QC report (all tests, one branch, one month)
# ---------------------------------------------------------------------------

TREND_LABEL = {"ok": "OK", "watch": "Watch", "alert": "ALERT", "insufficient": "< 5 pts"}
TREND_RGB = {"ok": (46, 125, 50), "watch": (249, 168, 37), "alert": (198, 40, 40),
             "insufficient": (120, 120, 120)}


def _fmt(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


def _sigma_rgb(sig):
    if sig is None:
        return (120, 120, 120)
    if sig >= 4:
        return (46, 125, 50)
    if sig >= 3:
        return (249, 168, 37)
    return (198, 40, 40)


def generate_monthly_qc_pdf(
    lab_name: str,
    branch: str,
    month_label: str,
    sigma_window_label: str,
    summaries: list,
    tests_without_qc: List[str],
    trend_charts: Dict[str, bytes],
    prepared_by: str,
    signer_1_title: str,
    signer_2_title: str,
) -> bytes:
    """
    summaries : list of core.quality_summary.LevelSummary
    trend_charts : {"Test — Level": png_bytes} for the levels to chart
                   (normally only those with a trend alert/watch).
    Counts/verdicts come from the saved records via LevelSummary; this
    function only prints them.
    """
    pdf = QCReportPDF(lab_name=lab_name, branch=branch, orientation="L",
                      subtitle=f"Monthly QC Report — {month_label}")
    pdf.add_page()
    page_w = pdf.w - 20

    n_levels = len([s for s in summaries if s.n_runs > 0])
    counts = count_runs(summaries)          # distinct runs, not per-level records
    n_runs = counts["runs"]
    n_rej = counts["rejected_runs"]
    n_alert = sum(1 for s in summaries if s.trend.status == "alert")
    n_low_sigma = sum(1 for s in summaries if s.sigma.sigma is not None and s.sigma.sigma < 3)

    _section_title(pdf, "Month at a glance")
    pdf.sfont("", 9.5)
    pdf.multi_cell(0, 5.5, pdf.safe(
        f"Control levels run this month: {n_levels}    |    QC runs: {n_runs}    |    "
        f"Rejected runs: {n_rej}    |    Trend alerts (EWMA/CUSUM): {n_alert}    |    "
        f"Levels below 3 sigma: {n_low_sigma}"
    ))
    pdf.set_x(10)
    pdf.sfont("", 8)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(0, 4.5, pdf.safe(
        f"Runs/rejects/warnings = this month. CV, bias and Sigma = current lot over "
        f"{sigma_window_label}. Sigma = (TEa% - |Bias%|) / CV%. "
        "Trend = EWMA (lambda 0.2, L 3) and CUSUM (k 0.5, h 4) on lot-safe Z-scores. "
        "A '*' after CV means too few results, so the configured SD was used."
    ))
    pdf.set_text_color(0, 0, 0)
    pdf.set_x(10)
    pdf.ln(2)

    _section_title(pdf, "Results by test and control level")
    headers = ["Test", "Level", "Lot", "Runs", "Rej", "Warn", "N(lot)", "Mean", "CV%",
               "Bias%", "TEa%", "Sigma", "Quality / suggested rules", "Trend"]
    raw_w = [30, 24, 18, 11, 10, 11, 13, 17, 15, 16, 13, 13, 66, 20]
    scale = page_w / sum(raw_w)
    widths = [w * scale for w in raw_w]

    def _header():
        pdf.sfont("B", 7.5)
        pdf.set_fill_color(245, 245, 245)
        for h, w in zip(headers, widths):
            pdf.cell(w, 6, pdf.safe(h), border=1, fill=True, align="C")
        pdf.ln()

    _header()
    pdf.sfont("", 7.5)
    for s in summaries:
        sg = s.sigma
        rec = sg.recommendation
        quality = f"{rec.label}: {rec.rules}" if rec else ("No TEa set" if sg.tea_used is None else "-")
        row = [
            s.test_name, s.control_name, s.lot_number or "-", str(s.n_runs), str(s.n_reject),
            str(s.n_warning), str(sg.n), _fmt(sg.observed_mean),
            _fmt(sg.cv_used) + ("*" if sg.cv_source == "configured" else ""),
            _fmt(sg.bias_used), _fmt(sg.tea_used, 1), _fmt(sg.sigma, 1), quality,
            TREND_LABEL.get(s.trend.status, s.trend.status),
        ]
        if pdf.get_y() > pdf.h - 25:
            pdf.add_page()
            _header()
            pdf.sfont("", 7.5)
        for i, (val, w) in enumerate(zip(row, widths)):
            if i == 4 and s.n_reject:
                pdf.set_text_color(198, 40, 40)
            elif i == 11:
                pdf.set_text_color(*_sigma_rgb(sg.sigma))
            elif i == 13:
                pdf.set_text_color(*TREND_RGB.get(s.trend.status, (0, 0, 0)))
            text = pdf.safe(val)
            # keep long cells on one line
            while pdf.get_string_width(text) > w - 1.5 and len(text) > 3:
                text = text[:-2] + "…" if pdf.unicode_font_available else text[:-4] + "..."
            pdf.cell(w, 5.5, text, border=1, align="L" if i in (0, 1, 12) else "C")
            pdf.set_text_color(0, 0, 0)
        pdf.ln()

    if tests_without_qc:
        pdf.ln(3)
        _section_title(pdf, "Active tests with NO QC recorded this month")
        pdf.sfont("", 9)
        pdf.multi_cell(0, 5, pdf.safe(", ".join(tests_without_qc)))
        pdf.set_x(10)

    actions = []
    for s in summaries:
        name = f"{s.test_name} ({s.control_name})"
        if s.n_reject:
            actions.append(f"{name}: {s.n_reject} rejected run(s) this month — confirm each has a "
                           "closed investigation (root cause, corrective action, repeat QC).")
        if s.trend.status == "alert":
            actions.append(f"{name}: {s.trend.message}")
        elif s.trend.status == "watch":
            actions.append(f"{name}: trend WATCH — {' '.join(s.trend.notes) or s.trend.message}")
        if s.sigma.sigma is not None and s.sigma.sigma < 3 and s.sigma.recommendation:
            actions.append(f"{name}: Sigma {s.sigma.sigma:.1f} — {s.sigma.recommendation.advice}")
    pdf.ln(3)
    _section_title(pdf, "Actions needed")
    pdf.sfont("", 9)
    if actions:
        for a in actions:
            if pdf.get_y() > pdf.h - 25:
                pdf.add_page()
                pdf.sfont("", 9)
            pdf.set_x(10)
            pdf.multi_cell(0, 5, pdf.safe(f"- {a}"))
    else:
        pdf.multi_cell(0, 5, pdf.safe("None — no rejects, trend alerts or low-sigma tests this month."))
    pdf.set_x(10)
    pdf.sfont("", 7.5)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(0, 4.5, pdf.safe(
        "Sigma-based rule suggestions and EWMA/CUSUM signals are advisory. They do not change "
        "the accept/reject decision saved at QC entry. Changing the QC rules for a test needs "
        "the laboratory director's approval."
    ))
    pdf.set_text_color(0, 0, 0)
    pdf.set_x(10)

    for label, png in trend_charts.items():
        if not png:
            continue
        pdf.add_page()
        _section_title(pdf, f"Trend chart — {label}")
        with _temp_png(png) as tmp:
            pdf.image(tmp, x=10, w=min(page_w, 230))

    # sign-off
    if pdf.get_y() > pdf.h - 45:
        pdf.add_page()
    pdf.ln(8)
    _section_title(pdf, "Sign-off")
    y = pdf.get_y()
    half = page_w / 2
    pdf.sfont("", 9)
    pdf.set_xy(10, y)
    pdf.cell(half - 10, 5, pdf.safe(f"Prepared by: {prepared_by}"))
    pdf.set_xy(10 + half, y)
    pdf.cell(half - 10, 5, pdf.safe(f"Reviewed & approved by: {signer_2_title}"))
    pdf.set_xy(10, y + 14)
    pdf.cell(half - 10, 0, "", border="T")
    pdf.set_xy(10 + half, y + 14)
    pdf.cell(half - 10, 0, "", border="T")
    pdf.set_xy(10, y + 15)
    pdf.sfont("", 7.5)
    pdf.cell(half - 10, 5, pdf.safe(f"{signer_1_title} — Signature / Date"))
    pdf.set_xy(10 + half, y + 15)
    pdf.cell(half - 10, 5, pdf.safe(f"{signer_2_title} — Signature / Date"))

    return bytes(pdf.output())
