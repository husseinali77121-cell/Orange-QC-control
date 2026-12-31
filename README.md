# Orange Lab — BK-280 QC / Westgard Decision Support Program

A standalone Streamlit app for running **internal QC** on the BIOBASE BK-280
chemistry analyzer: enter control results, get an instant Westgard multirule
verdict (status / rule / interpretation / recommended action), track a
Levey-Jennings chart per test/level, keep a full audit history with a
structured investigation workflow, and print a signed-off PDF summary.

Built to slot into the same deployment workflow as the other Orange Lab
apps (HVMS, Send-Out System): Streamlit + GitHub Contents API persistence,
deployed on Streamlit Community Cloud.

## خلاصة سريعة (TL;DR بالعربي)

1. تعمل `Test Setup` مرة واحدة (محتاج admin password منفصل): تدخل اسم
   التحليل، الوحدة، وكل مستوى كنترول (Level 1/2/3) بالـ Mean/SD/Lot بتاعته.
2. كل يوم تدخل نتيجة الكنترول في `QC Entry` — البرنامج يحسب Z-score فورًا
   ويطلعلك: **Status** (Accept / Warning / Reject) + **اسم القاعدة**
   (Westgard rule) + **تفسير** + **الإجراء المطلوب**. نفس القرار ده هو
   اللي هيتحفظ ويتعرض في كل مكان تاني (مفيش إعادة حساب تختلف النتيجة).
3. `Levey-Jennings` بيرسم النتائج، وفيه وضع Z-score موحّد آمن حتى لو
   اتغير الـ lot في نص المدة.
4. `QC History` فيه سجل كل الـ runs + investigation form كامل (root
   cause / corrective / preventive action) لو حصل Reject، وبيسجل كل
   تعديل بدل ما يمسح القديم.
5. `Reports` يطلعلك PDF جاهز للطباعة والتوقيع (فني + مدير المعمل).

---

## 0h. Changelog — v1.8 (31 Dec 2026)

- **Investigation (CAPA):** it can't be closed while the responsible person, root cause, corrective action or recheck QC result is empty ("-" counts as empty). The page names what is missing and saves nothing; what was typed stays. Immediate and preventive action are optional, and "open" / "investigating" can be saved with anything empty. Investigations closed before this are not touched.

## 0g. Changelog — v1.7 (31 Dec 2026)

- **Home page:** a rejected run whose investigation (CAPA) is not closed stays on the home page after the month ends, up to 12 months back, with its date. A button opens QC History from the oldest one. The counts of the month are still the month's.
- **QC Health by Test:** until the first run of a new month, the last run of the month before is shown instead of nothing.
- **GitHub:** a past month is downloaded once, and again only after it changed.

## 0f. Changelog — v1.6 (31 Dec 2026)

- **Single-test report:** the lot number, mean, SD and CV come from the results that are printed, not from the lot in force on the day of printing. A period with two lots lists each one with its dates, and the log says where each starts. Raw-unit charts draw every lot on its own mean.
- **New lot:** the rules that count several runs (2-2s, 4-1s, 10x, 8x/9x/12x/7T) start again on a new lot or on corrected limits. 1-2s and 1-3s are unchanged.
- **Calibration or another corrective action:** QC Entry has a box for it. Ticking it (with what was done, saved with the operator's name) starts the count again from that run; without it the older results still count. It shows in QC History, on the charts and on the report. Engine 1.4.0.
- **Correct a saved lot** (Test Setup): mean, SD, lot number, expiry or date, with a reason. The change is logged; saved results and verdicts are not changed, and the ones that would now differ are listed.
- **Charts:** a result beyond ±4 SD is drawn (up to ±6 SD, then as a triangle with its Z written).

## 0e. Changelog — v1.5 (31 Dec 2026)

- **Mean/SD check:** before a new lot or a new test is saved, values that look mistyped are listed and wait for "The values match the insert": SD above 15% or below 1% of the mean, a mean more than 25% away from the last lot, an SD twice as wide or as narrow as in the last lot, or another level's values. Who confirmed is stored with the test. The limits are at the top of `core/limits_check.py`.
- **Lots already saved** get the same check in QC Entry and in Test Setup until an admin confirms them. No saved mean, SD or verdict is changed.
- **Forms:** what was typed for one level or test no longer stays in the boxes for the next one (new lot, new test, quality goals).

## 0d. Changelog — v1.4 (24 Dec 2026)

- **Limits:** a result exactly on ±1/2/3SD no longer violates the rule (engine 1.3.0). Saved verdicts are not changed.
- **History:** deleting one level re-judges the other level of that run; after a correction or a delete, later runs whose verdict would now differ are listed (never changed).
- **Storage:** month files above 1 MB open; two phones saving at the same moment neither lose a result nor store the same run twice; reads are cached for 60 seconds, and refreshed on Evaluate & Save.
- **Connection:** no internet or a refused token shows a plain Arabic message instead of a traceback (replaces PR #3).
- **Clock:** dates and saved times are Cairo time (the server runs on UTC).
- **Sigma & trends:** two lots with the same mean/SD are no longer mixed; an alert names the side of the latest shift; no CLIA suggestion for CA 125, CK-MB, urine tests; amylase, CK, LDH and magnesium added.

## 0c. Changelog — v1.3 (Dec 2026 line-by-line review)

A second full review, this time running the code instead of reading it. Every
item below was reproduced before it was fixed, and each one has a test that
fails on the old behaviour.

| Severity | Defect (verified) | Fix |
|---|---|---|
| P0 | **Local mode read/wrote `./data/data/`.** The logical paths already began with `data/` and `LOCAL_DATA_DIR` already ended in `data`. Symptom: after saving, the app still looked empty (it read a different folder than the README and `.gitignore` describe), and locally saved QC records fell outside `.gitignore`'s `data/*.json`, so they could be committed to the code repo by accident. | Logical paths are bare (`test_definitions.json`, `qc_records_YYYY-MM.json`); only the GitHub path gets the `data/` prefix, so existing data repos are unchanged. `tests/test_local_mode_paths.py`. |
| P0 | **Levey-Jennings crashed** (`AttributeError: 'NoneType' object has no attribute 'mean'`) whenever no lot was active on the chosen date, e.g. the only lot is dated next month, or a lot was registered with a future effective date. Raw-units chart mode only. | `ControlLevel.reference_version()` falls back to the lot the plotted records were actually scored against, and the page stops with a clear message if there is no lot at all. `tests/test_pages_smoke.py`. |
| P0 | **The PDF report crashed** the same way (`'NoneType' has no attribute 'lot_number'`), so a technologist could not print a report for that date range. | Same fallback in the report page. `tests/test_pages_smoke.py`, `tests/test_pdf_report.py`. |
| P0 | **Every PDF silently lost non-ASCII text.** `assets/fonts/` (the "bundled DejaVu Sans" from v1.1) was never in the repo, so the report always fell back to Helvetica + the ASCII sanitizer: the em dash printed as `-`, "La Cité" as "La Cite", and the rule names as `1-2s` instead of `1₂s`. | The font is resolved from `assets/fonts/` first, then from matplotlib's bundled DejaVu Sans (matplotlib is already a dependency). Real Unicode output now works with no binary files to remember. `tests/test_pdf_report.py`. |
| P1 | **Creating a test with an existing name replaced it**, wiping its control levels and every lot version on record. | Refused, with a pointer to "New lot" for the common case. `tests/test_pages_smoke.py`. |
| P1 | **The monthly PDF counted per-level records as runs**: a two-level rejected run printed "Rejected runs: 2" (the same overstatement `app.py` had already been fixed for). | Distinct run counts via `core/run_assembly.count_runs()`. `tests/test_run_assembly.py`. |
| P1 | **QC Entry kept a stale run number** when the date changed (the widget kept its value), so a run could be saved under the previous day's number, which then skewed the run grouping and every across-run rule. | The widget is keyed by date; after a save the form clears and the number recomputes from what is stored. |
| P1 | **A run entered level-by-level was never evaluated as one run**: entering Level 2 after Level 1 was saved skipped the within-run rules (2-2s within-run, R-4s) and left Level 1's stored verdict stale, so the same run had two verdicts depending on submission order. | QC Entry assembles the whole run (`core/run_assembly.merge_run_points`), evaluates it once, and refreshes the already-saved levels with an audit entry. `tests/test_pages_smoke.py`. |
| P1 | **Admin correction carried the wrong reason and confirmation**: the reason box and the "I confirm" checkbox shared one key across records, so a reason typed for record A stayed when record B was selected, and B could be changed with A's reason and without anyone confirming B. | Widget keys are per record. |
| P1 | **A failed storage write showed a raw traceback** after the page had already printed a verdict or "Investigation saved". | Every write path catches the error and says plainly that nothing was saved. |
| P2 | Chart branch selectors on Levey-Jennings / Reports / Sigma defaulted to the FIRST configured branch, so a technologist signed in at Diamond opened La Cité's data unless they noticed. | Defaults to the signed-in branch. |
| P2 | A QC result could be saved with a **future date** (default date input, one click away), where later runs read it as history. | Refused with a clear message. `tests/test_pages_smoke.py`. |
| P2 | The ±SD band labels on the PDF chart were drawn at the plot's right edge and got cropped: "+3SD" printed as "3SD", "Mean" half cut. | Labels sit inside the axes on a small white plate. |
| P2 | Chart PNGs were written to fixed `/tmp` names, so two people generating reports at the same moment could embed each other's chart. | Unique temp file per chart. |
| P2 | `fpdf2`'s `ln=` parameter is deprecated (and `requirements.txt` allows any 2.x, so a future release can remove it, breaking every report). | Replaced with `new_x`/`new_y`. |
| P2 | Every page re-downloaded overlapping month files: QC Entry once per control level, Reports/Sigma twice for overlapping windows. On GitHub mode that is seconds of waiting on every click. | `load_qc_history_for_levels()` (one backward scan for all levels) and `load_qc_records_by_month()` (one read per month). `tests/test_data_manager_loading.py`. |
| P3 | `.streamlit/secrets.toml.example` did not mention `qc_admin_password`, so following the setup instructions left Test Setup locked with no hint. | Added, with a note on what it gates. |
| P3 | `QCRecord.from_dict()` raised `TypeError` on any record carrying an extra key (e.g. `correction_reason` written by the admin correction). Dead code today, a trap tomorrow. | Unknown keys are ignored. `tests/test_models.py`. |

**Test count:** 100 before this pass, **138 now**, all passing
(`python -m pytest -q`). New files: `test_local_mode_paths.py`,
`test_run_assembly.py`, `test_models.py`, `test_pdf_report.py`,
`test_data_manager_loading.py`, `test_pages_smoke.py`. The last one executes
all seven pages through `streamlit.testing.AppTest`, which is what would have
caught both P0 crashes.

**Migration note:** if you ever ran the app in LOCAL mode before v1.3, its
files are under `./data/data/`. Move them up one level
(`mv data/data/*.json data/`) or they will look lost.

**Still open, needs a decision or data from you:** see §5a.

## 0. Changelog — v1.2 (Sigma-metrics, EWMA/CUSUM, monthly report)

| Area | What's new |
|---|---|
| Quality goals | **Test Setup → 🎯 Quality goals**: TEa per test (as "X% or Y units, whichever is greater"), its source, and an optional EQA/peer bias. CLIA acceptance limits (in force since July 2024) are suggested automatically from the test name — always check the unit. Urea: the CLIA limit is for BUN; a note explains the conversion. |
| Sigma-metrics | `core/sigma.py`: Sigma = (TEa% − \|Bias%\|) / CV%, using the current lot only. CV falls back to the configured Mean/SD when there are fewer than 3 results; under 20 results the value is marked preliminary. Advisory Westgard Sigma Rules (6σ → 1-3s … <3σ → full multirule / fix the method). |
| Trend monitors | `core/trend_monitor.py`: EWMA (λ=0.2, L=3) and two-sided CUSUM (k=0.5, h=4) on lot-safe Z-scores — catches small persistent shifts (~1 SD) earlier than the Westgard rules, which matters when a test gets a control only once a month. |
| New page | **6 · Sigma & Trends**: one table for all tests/levels (Sigma, suggested rules, trend status) plus EWMA/CUSUM charts per level. |
| Reports | **Monthly report (all tests)**: landscape PDF for one branch and month — runs/rejects/warnings for the month, Sigma over a longer window (default 6 months), trend status, active tests with no QC that month, an "Actions needed" list, trend charts for Alert/Watch levels, and Shift Manager / C.O.O sign-off. The single test/level report is unchanged. |
| Housekeeping | Page files renamed to plain ASCII names (`1_Test_Setup.py` …). The old names had been garbled by a zip/encoding round-trip, so the sidebar showed broken characters. |

**Still advisory, by design:** Sigma rule suggestions and EWMA/CUSUM signals never change the accept/reject verdict that QC Entry saves. Applying Sigma-based rules per test inside the Westgard engine is a QA decision that needs the director's sign-off first.

**Tested here:** 56 new unit tests (sigma, trend monitors, summary builder) on top of the existing 29 — 85 total, all passing. The EWMA/CUSUM Matplotlib chart was rendered and checked. Streamlit, Plotly and fpdf2 weren't installable in this sandbox, so the new page and the monthly PDF are compile-checked only. Run one monthly report locally before relying on it.

**Note (fixed in v1.3):** `assets/fonts/` (DejaVu Sans) is mentioned below but isn't in the repo. PDFs no longer degrade because of it: the font is now also resolved from matplotlib's bundled DejaVu Sans. Dropping the two TTFs into `assets/fonts/` still pins a specific version.

## 0b. Changelog — v1.1 (post-review fixes)

A full code review found several real bugs in v1.0. All of the following
are fixed and covered by tests where the sandbox allowed it (no network
access here to install streamlit/fpdf2/plotly, so those three stayed at
compile-check level — please run `streamlit run app.py` once on your end
before trusting it with real QC data):

| # | Issue found | Fix |
|---|---|---|
| P0 | PDF generation crashed on the em-dash and on subscript rule names (`Helvetica` core font is Latin-1 only) | Embedded DejaVu Sans (bundled in `assets/fonts/`, pulled from matplotlib's own files — no network needed) as a real Unicode font, plus a defensive sanitizer (`core/text_sanitize.py`) as a second safety net. 8 new tests lock this in. |
| P0 | QC Entry could say REJECT while Levey-Jennings/Reports showed WARNING for the same run, because those pages re-ran the engine one level at a time | Those pages no longer call the engine at all — they read the `overall_status` / `violated_rules` that were persisted at entry time. One computation, one source of truth, everywhere. |
| P0 | QC history fed to the engine wasn't filtered by branch — La Cité and Diamond results could be treated as one continuous series | `data_manager.load_qc_history_for_level()` now filters by branch (and level) explicitly. |
| P1 | Fixed "last 3 calendar months" history window was too short for 10x/12x/7T on a low-frequency test | Replaced with a backward search that keeps pulling months until it has enough points (or hits a sane cap) — see `load_qc_history_for_level`. |
| P1 | `extended_rules` on/off wasn't stored per record, so a historical verdict couldn't be audited later | `QCRecord` now stores `extended_rules_enabled` and `engine_version` at entry time. |
| P1 | `active_version()` could silently return a *future* lot's mean/SD if nothing was effective yet | Now returns `None` (no valid configuration) — QC Entry surfaces this as a clear warning instead of scoring against the wrong reference. |
| P1 | Duplicate QC submissions (e.g. double-click Save) weren't blocked | `data_manager.find_existing_record()` checks branch+test+level+date+run before saving; duplicates are rejected with a clear message. |
| — | CAPA was a single free-text box, overwritten with no trace | Replaced with a structured investigation record (status, responsible person, immediate/root cause/corrective/preventive action, recheck QC, opened/closed by+when) — see `pages/4`. |
| — | CAPA edits silently overwrote the previous value | `update_qc_record()` now appends an `audit_events` entry (who/when/field/old→new) for every changed field, shown in QC History. |
| — | Dashboard counted per-level *records*, not *runs* — a 2-level rejected run showed as "2 rejected" | `app.py` now groups records back into runs by (test, date, run_number) before counting anything, and adds a "QC Health by Test" overview. |
| — | Levey-Jennings/Reports plotted raw results across a lot change against one (wrong) set of bands | Added a **standardized Z-score chart mode** (fixed ±1/2/3 bands, always lot-correct) — default, with raw-units still available for single-lot ranges. |
| — | Any technologist could change Mean/SD/lot from the same login used for daily entry | Added `core.auth.require_admin()` — a separate password gate on `Test Setup` (and on corrections in QC History). Since Dec 2026 admin pages stay closed until `qc_admin_password` is set in secrets. |
| — | Lot setup accepted overlapping/duplicate effective dates and expiry-before-effective dates | Both are now validated and rejected on the "new lot" form. |

**Not done in this pass** (flagged, not silently dropped — see §5): full
username/role-based auth, Sigma-metrics rule selection, the QC-gate
integration with report release, multi-branch comparison dashboard, EQA/PT
logging. These are genuinely separate features, not bug fixes, and are
scoped out on purpose rather than rushed.

---

## 1. Architecture

```
orange_qc_control/
├── app.py                          # login + home dashboard (run-level metrics, QC health by test)
├── pages/
│   ├── 1_Test_Setup.py             # tests & control levels (admin-gated, versioned lots, TEa/bias)
│   ├── 2_QC_Entry.py               # enter results -> instant Westgard verdict (source of truth)
│   ├── 3_Levey_Jennings.py         # chart from SAVED verdicts, standardized Z-score option
│   ├── 4_QC_History.py             # audit log + structured CAPA + admin correct/delete
│   ├── 5_Reports.py                # single test/level PDF + monthly all-tests PDF
│   └── 6_Sigma_and_Trends.py       # Sigma-metrics + EWMA/CUSUM trend monitoring (advisory)
├── core/
│   ├── models.py                   # TestDefinition / ControlLevel / LevelVersion / QCPoint / QCRecord
│   ├── westgard_engine.py          # pure-logic rule engine (no Streamlit/IO — unit testable)
│   ├── run_assembly.py             # one run = one verdict (merge levels, count distinct runs)
│   ├── data_manager.py             # GitHub Contents API persistence + local-mode fallback
│   ├── date_utils.py               # pure month-range helpers (unit tested)
│   ├── text_sanitize.py            # pure PDF/CSV text-safety helpers (unit tested)
│   ├── sigma.py                    # Sigma-metric + advisory Westgard Sigma Rules (unit tested)
│   ├── trend_monitor.py            # EWMA / CUSUM on lot-safe Z-scores (unit tested)
│   ├── quality_summary.py          # one summary row per test/level (pages 5 and 6 share it)
│   ├── auth.py                     # operator/branch login + separate admin gate
│   ├── charts.py                   # Levey-Jennings: raw-unit + standardized Z-score, Plotly + Matplotlib
│   ├── trend_charts.py             # EWMA/CUSUM charts, Plotly + Matplotlib
│   └── pdf_report.py               # fpdf2 reports, Unicode font (assets/ or matplotlib's DejaVu)
├── tests/                          # 138 tests: pure logic + real page runs + real PDF bytes
├── assets/                         # optional fonts/ (drop DejaVu TTFs to pin), logo PNG
├── data/                           # local-mode JSON storage (gitignored)
├── .streamlit/secrets.toml.example
├── requirements.txt
└── .gitignore
```

**Data-flow rule that fixes the P0 consistency bug:** `QC Entry` is the
*only* place that calls `evaluate_run()` and decides a verdict. Every
other page (`Levey-Jennings`, `QC History`, `Reports`, `app.py`) reads
`overall_status` / `violated_rules` back from the saved record. If you
add a new display of QC data later, follow the same rule — never
re-derive a verdict for display.

## 2. The Westgard rule engine — how it actually decides

Unlike a simple "one point → one rule" lookup, `core/westgard_engine.py`
distinguishes **within-run** rules (comparing two control levels run
together) from **across-run** rules (comparing a level's history over time):

"Beyond" means strictly past the limit: a control lying exactly on ±2SD or ±3SD
is inside it (Westgard: "exceeds the limit").

| Rule | Scope | Status | Meaning |
|---|---|---|---|
| 1-2s | across-run | Warning (trigger only) | One control beyond ±2SD — check the other rules before deciding |
| 1-3s | across-run | Reject | One control beyond ±3SD — random error |
| 2-2s (within-run) | within-run | Reject | Both levels in the same run beyond ±2SD, same side — systematic error |
| 2-2s (across-run) | across-run | Reject | Same level beyond ±2SD, same side, two runs in a row — systematic error |
| R-4s | within-run | Reject | One level above +2SD and another below −2SD in the same run — random error |
| 4-1s | across-run | Reject | Same level beyond ±1SD, same side, 4 runs in a row — systematic error |
| 10x̄ | across-run | Reject | Same level on the same side of the mean for 10 runs in a row — systematic error |
| 8x̄ / 9x̄ / 12x̄ / 7T | across-run | Reject (optional) | Extended multirule — off by default, toggle per your QC SOP |

Every violation returned by the engine carries `rule_name`, `status`,
`error_type` (random / systematic / trend), `interpretation`, and
`action` — that's what QC Entry prints, so nobody has to memorize what
"2-2s" means at 7am. Each rule also has a `name_ascii` fallback used by
the PDF/CSV path, and `ENGINE_VERSION` is stamped on every saved record.

**Lot changes are handled correctly.** Each control level keeps a
*history* of mean/SD "versions" tied to an `effective_from` date. A QC
result entered under the old lot is always scored against the old
mean/SD — changing to a new lot on Test Setup does not silently rewrite
the Z-scores (and therefore the rule verdicts) of past runs.
`active_version()` returns `None` (not a wrong future lot) if nothing was
effective yet on the requested date.

Validated with **170 tests** in `tests/` (pure logic, the PDF byte output, and
all seven pages executed through `streamlit.testing.AppTest`), all passing.

## 3. Running it

```bash
pip install -r requirements.txt
streamlit run app.py
```

If `.streamlit/secrets.toml` doesn't exist yet, the app runs in
**local mode** and writes JSON under `./data/` — good for testing on
Termux before you connect it to a real data repo.

## 4. Deploying like your other apps (GitHub + Streamlit Cloud)

1. Create a **private** data repo (or reuse a private repo, same pattern as
   the HVMS data repo) and generate a fine-grained PAT scoped to
   **Contents: Read and write** on that repo only.
2. Copy `.streamlit/secrets.toml.example` → `.streamlit/secrets.toml`,
   fill in `github_token`, `github_repo`, `github_branch`,
   `qc_access_password`, `qc_admin_password`, `branches`. **Do not commit
   this file** (already gitignored).
3. Push the code repo to GitHub (private, same as your other code repos):
   ```bash
   cd orange_qc_control
   git init
   git add .
   git commit -m "Initial commit: BK-280 QC / Westgard program (v1.1)"
   git branch -M main
   git remote add origin https://github.com/<you>/orange-lab-qc.git
   git push -u origin main
   ```
4. On Streamlit Community Cloud: New app → point at the repo/branch/`app.py`
   → paste the same secrets into the app's Secrets manager (not the repo).

## 5. Ideas for future development (not built yet — flagging for you & Dr. Tarek)

- **Sigma-metrics based rule selection (Westgard "Sigma Rules").** Right
  now every test uses the same fixed multirule set. The more modern,
  evidence-based approach calculates a Sigma-metric per test (from bias +
  imprecision + TEa) and *selects* which rules/N apply per analyte — tight
  rules for low-Sigma tests, relaxed rules (fewer false rejects) for
  high-Sigma tests. Worth adding once you have enough bias/TEa data per
  analyte.
- **QC-gate on report release.** The same way Culture Analyzer gates PDF
  release on dose-band approval, HVMS/reporting tools could check
  "is today's QC for this analyte currently REJECTed?" before allowing a
  patient report to print — a real patient-safety interlock. This would be
  a full workflow: Enter QC → Evaluate → (In control → release allowed) or
  (Reject → results locked → investigation → corrective action → repeat QC
  → release).
- **Full username/role-based auth** (Technologist / Supervisor / Lab
  Director) instead of the current operator-name + shared-password model —
  the current admin-password gate on Test Setup is a proportionate interim
  step, not the end state.
- **Due/missed QC reminders**, e.g. wiring into the same alarm mechanism
  you use elsewhere, so a branch that hasn't logged today's Level 1/2 by a
  cut-off time gets flagged.
- **Multi-branch analytics dashboard** — same test/level, La Cité vs
  Diamond, comparing mean/CV/drift/rejection rate side by side to catch a
  branch-specific instrument problem the single-branch view would miss.
- **Peer-group / EQA import** — a place to log external quality assessment
  (EQA/PT) results alongside internal QC, since both feed into the same
  Sigma-metric story above.
- **Arabic branding on the PDF.** DejaVu Sans (now embedded) doesn't cover
  Arabic script. You've already solved Arabic shaping/bidi rendering for
  the semen-analysis worksheet and the price-list invoices — that same
  font/reshaping approach can be ported into `pdf_report.py` if you want
  the tagline "للتحاليل الطبية" or Arabic operator names on the QC report.
- **Richer home dashboard** (large status cards, mini sparklines per test)
  — the current "QC Health by Test" list is a first pass in that
  direction, not the final UI.

## 5a. Open items that need your decision or data (v1.3)

These are the things the review could not close by itself, deliberately left
open rather than guessed at:

1. **`Data/` vs `data/`**: the repo still carries an empty `Data/` folder next
   to the `data/` the app writes. Harmless, but it is what confused the local
   mode path in the first place. Delete it when convenient (I left it alone).
2. **A shared login**: one QC password + a typed operator name. That is fine
   for ISO traceability of "who ran it", but anyone can type anyone's name.
   Per-person logins are a decision for you and Dr. Tarek, not a bug fix.
3. **One level at a time**: a level entered on its own now completes the last run
   instead of opening a new one, and until every level with a lot in force is in,
   the run reads INCOMPLETE and releases nothing. The rule behind it is two
   control materials of different concentration each day of testing (42 CFR
   493.1256(d)(3)(i)). A test that is meant to run on one level needs only that
   level set up on Test Setup.
4. **CLIA TEa table**: the suggestions in `core/sigma.py` were checked
   against the CLIA 2025 table on westgard.com on 24 Dec 2026. Each test's
   TEa still needs Dr. Tarek's sign-off before Sigma numbers are used for
   decisions.
5. **Sigma-based rule selection per test**: still advisory by design; switching
   the engine to per-test rule sets is a QA decision.
6. **Arabic on the PDF**: DejaVu has no Arabic glyphs, so Arabic names still
   print as `[non-Latin text]`. Arabic shaping needs a font + reshaping step
   (the same approach used on the semen worksheet / price lists).
7. **A CI workflow**: the repo has no `.github/workflows`. Adding one that runs
   `pytest` on every push is a five-line file; I did not add it because you did
   not ask for a change to how the repo is built.

## 6. What still needs a live run before you trust it with real data

The test suite now runs every page and generates real PDFs, so the "compile
checked only" caveat from v1.1 is gone. What it still cannot prove:

- A real `streamlit run app.py` on your machine/Termux against your real
  secrets (GitHub data repo, passwords, branches).
- Printing one monthly and one single-test PDF on the actual printer, to check
  the sign-off lines land where you want them.
- Behaviour under two people entering QC at the same time (the retry-on-409
  path exists but has only been exercised with a mocked API).

Recommended first live pass: Test Setup → QC Entry (two levels) → Levey-Jennings
→ Reports, then one monthly report.

## 7. Governance note

Like your other clinical software, the *rule catalogue* in
`core/westgard_engine.py::RULE_INFO` (which rule → which action) is a
clinical/QA decision, not just a coding one — recommend Dr. Tarek reviews
and signs off on the exact rule set and reject/warning thresholds before
this goes live for patient-affecting QC decisions, the same way he
countersigns guideline citations and dose bands elsewhere. The
"Clinical/QA verification matrix" idea from the review (a signed table of
scenario → expected → actual, including the now-fixed branch-isolation
and duplicate-run cases) is worth doing as a real sign-off document once
you've run it live.
