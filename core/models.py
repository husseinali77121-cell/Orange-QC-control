"""
core/models.py
--------------
Data structures used across the Orange Lab QC / Westgard program.

Design notes
------------
- A `TestDefinition` describes an analyte (e.g. Glucose) run on the BK-280,
  with 1-3 control levels (Level 1 / 2 / 3). Each control level can have
  MULTIPLE `LevelVersion`s over time (new lot -> new mean/SD). This matters
  because a QC result entered in July must always be scored against the
  mean/SD that was active in July, even if the lot changes in August.
  We never retroactively rewrite history when a new lot is set up.

- A `QCPoint` is a single control result (one level, one run, one date)
  already carrying the mean/SD that was used to score it, plus the
  computed z-score. This is the unit the Westgard engine operates on.

- A `QCRecord` is the persisted form of a QCPoint plus bookkeeping fields
  (branch, operator, rule evaluation result, CAPA/investigation note).
"""

from dataclasses import dataclass, field, fields, asdict
from typing import Optional, List, Dict, Any
import uuid

from core.date_utils import lab_today


# ---------------------------------------------------------------------------
# Test / control level configuration
# ---------------------------------------------------------------------------

@dataclass
class LevelVersion:
    """One mean/SD 'era' for a control level (tied to a lot number)."""
    effective_from: str            # ISO date "YYYY-MM-DD"
    lot_number: str
    expiry_date: Optional[str]
    mean: float
    sd: float

    @property
    def cv_percent(self) -> float:
        if self.mean == 0:
            return 0.0
        return round((self.sd / self.mean) * 100, 2)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "LevelVersion":
        return LevelVersion(**d)


@dataclass
class ControlLevel:
    """A control level (e.g. 'level_1') for a given test, with its history
    of mean/SD versions."""
    level_id: str                  # "level_1" / "level_2" / "level_3"
    control_name: str              # e.g. "Level 1 (Low)"
    versions: List[LevelVersion] = field(default_factory=list)

    def active_version(self, on_date: Optional[str] = None) -> Optional[LevelVersion]:
        """Return the version that was in effect on `on_date` (default: today).

        Returns None if no version had started yet by that date — e.g. the
        first lot is only effective from 2026-09-01 and `on_date` is
        2026-08-19. Callers MUST treat None as "no valid configuration for
        this date" (a configuration error to surface to the user), not
        silently fall back to a future lot's mean/SD — using a lot that
        didn't exist yet would score the QC result against the wrong
        reference and could hide a real error.
        """
        if not self.versions:
            return None
        target = on_date or lab_today().isoformat()
        candidates = [v for v in self.versions if v.effective_from <= target]
        if not candidates:
            return None
        return sorted(candidates, key=lambda v: v.effective_from)[-1]

    def reference_version(
        self,
        on_date: Optional[str] = None,
        fallback_records: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[LevelVersion]:
        """Like `active_version`, but for DISPLAY purposes only.

        A chart or a PDF still has to draw reference bands when no lot is
        active today (e.g. the only lot starts next month, or a lot was
        entered with a future effective date by mistake). Before Dec 2026
        pages 3 and 5 called `active_version()` and then read `.mean` off
        it, so that situation raised AttributeError and the page/report
        crashed. This returns the newest lot that was actually used by the
        records being displayed, and only then the newest configured lot —
        never a silent guess at scoring time (QC Entry still uses
        `active_version` and refuses to score without one).
        """
        version = self.active_version(on_date)
        if version is not None:
            return version
        for rec in reversed(fallback_records or []):
            for cand in self.versions:
                if cand.mean == rec.get("mean_used") and cand.sd == rec.get("sd_used"):
                    return cand
        if self.versions:
            return sorted(self.versions, key=lambda v: v.effective_from)[-1]
        return None

    def has_duplicate_effective_date(self, effective_from: str) -> bool:
        return any(v.effective_from == effective_from for v in self.versions)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level_id": self.level_id,
            "control_name": self.control_name,
            "versions": [v.to_dict() for v in self.versions],
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "ControlLevel":
        return ControlLevel(
            level_id=d["level_id"],
            control_name=d["control_name"],
            versions=[LevelVersion.from_dict(v) for v in d.get("versions", [])],
        )


@dataclass
class TestDefinition:
    test_id: str                   # slug, e.g. "glucose"
    test_name: str                 # display name, e.g. "Glucose"
    unit: str                      # e.g. "mg/dL"
    method: str = ""                # e.g. "Hexokinase"
    analyzer: str = "BIOBASE BK-280"
    levels: Dict[str, ControlLevel] = field(default_factory=dict)
    active: bool = True
    created_at: str = ""
    updated_at: str = ""
    # Quality goals for Sigma-metrics (all optional; older data files
    # without these keys load fine). TEa is "tea_percent % or tea_abs units,
    # whichever is greater". bias_percent is the EQA/peer bias, if known.
    tea_percent: Optional[float] = None
    tea_abs: Optional[float] = None
    tea_source: str = ""
    bias_percent: Optional[float] = None
    bias_source: str = ""
    # Lots whose unusual mean/SD an admin has looked at and confirmed (core/limits_check.py).
    limits_confirmed: List[Dict[str, Any]] = field(default_factory=list)
    # Append-only: every correction of a saved lot, {level_id, at, by, reason, old, new}.
    lot_changes: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test_id": self.test_id,
            "test_name": self.test_name,
            "unit": self.unit,
            "method": self.method,
            "analyzer": self.analyzer,
            "levels": {k: v.to_dict() for k, v in self.levels.items()},
            "active": self.active,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "tea_percent": self.tea_percent,
            "tea_abs": self.tea_abs,
            "tea_source": self.tea_source,
            "bias_percent": self.bias_percent,
            "bias_source": self.bias_source,
            "limits_confirmed": self.limits_confirmed,
            "lot_changes": self.lot_changes,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "TestDefinition":
        return TestDefinition(
            test_id=d["test_id"],
            test_name=d["test_name"],
            unit=d.get("unit", ""),
            method=d.get("method", ""),
            analyzer=d.get("analyzer", "BIOBASE BK-280"),
            levels={k: ControlLevel.from_dict(v) for k, v in d.get("levels", {}).items()},
            active=d.get("active", True),
            created_at=d.get("created_at", ""),
            updated_at=d.get("updated_at", ""),
            tea_percent=d.get("tea_percent"),
            tea_abs=d.get("tea_abs"),
            tea_source=d.get("tea_source", ""),
            bias_percent=d.get("bias_percent"),
            bias_source=d.get("bias_source", ""),
            limits_confirmed=list(d.get("limits_confirmed") or []),
            lot_changes=list(d.get("lot_changes") or []),
        )


# ---------------------------------------------------------------------------
# QC data points / records
# ---------------------------------------------------------------------------

@dataclass
class QCPoint:
    """The minimal unit the Westgard engine works with."""
    level_id: str
    date: str           # ISO "YYYY-MM-DD"
    run_number: int
    result: float
    mean: float
    sd: float
    record_id: Optional[str] = None
    lot: str = ""
    # True when a calibration or another corrective action was done just before this run:
    # the across-run rules start counting again from it.
    restart: bool = False

    @property
    def lot_key(self):
        """A lot is its number AND its limits: the same lot with a corrected mean is a new series."""
        return (self.lot, self.mean, self.sd)

    @property
    def z(self) -> float:
        if not self.sd:
            return 0.0
        return (self.result - self.mean) / self.sd

    @property
    def sort_key(self):
        return (self.date, self.run_number)


@dataclass
class QCRecord:
    """Persisted QC entry, one per (test, level, run).

    `run_key` is the natural key used to detect duplicate submissions and
    to group records back into "runs" (a run may cover 1-3 levels):
    branch + test_id + date + run_number + level_id.

    `extended_rules_enabled` and `engine_version` are captured at entry
    time so a QC record stays auditable even if the rule set or the
    extended-rules setting changes later — you can always tell which
    ruleset actually produced a given historical verdict.

    `capa` holds the structured investigation/CAPA record for rejected
    runs (see core/data_manager.py). `capa_note` is kept only for backward
    compatibility with records written before the structured CAPA form
    existed; new code should read/write `capa`.

    `audit_events` is an append-only log of edits made to this record
    after it was first saved (e.g. CAPA updates) — old values are never
    silently overwritten without a trace.
    """
    id: str
    test_id: str
    test_name: str
    level_id: str
    control_name: str
    branch: str
    date: str
    run_number: int
    result: float
    unit: str
    mean_used: float
    sd_used: float
    lot_number: str
    operator: str
    overall_status: str            # "in_control" | "warning" | "reject"
    violated_rules: List[str] = field(default_factory=list)   # rule_ids
    extended_rules_enabled: bool = False
    engine_version: str = ""
    capa_note: str = ""             # deprecated — see `capa`
    capa: Optional[Dict[str, Any]] = None
    audit_events: List[Dict[str, Any]] = field(default_factory=list)
    timestamp: str = ""
    # {"what", "note", "by", "at"} when a corrective action was done just before this run.
    series_restart: Optional[Dict[str, Any]] = None

    @property
    def run_key(self) -> str:
        return f"{self.branch}|{self.test_id}|{self.date}|{self.run_number}|{self.level_id}"

    @property
    def z_score(self) -> float:
        if not self.sd_used:
            return 0.0
        return (self.result - self.mean_used) / self.sd_used

    def to_qc_point(self) -> QCPoint:
        return QCPoint(
            level_id=self.level_id,
            date=self.date,
            run_number=self.run_number,
            result=self.result,
            mean=self.mean_used,
            sd=self.sd_used,
            record_id=self.id,
            lot=self.lot_number or "",
            restart=bool(self.series_restart),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "QCRecord":
        """Tolerant loader: records in storage may carry extra keys written
        by later code paths (e.g. `correction_reason` from an admin
        correction, or `deleted_*` bookkeeping). Those used to raise
        TypeError here; unknown keys are now ignored."""
        known = {f.name for f in fields(QCRecord)}
        return QCRecord(**{k: v for k, v in d.items() if k in known})

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]
