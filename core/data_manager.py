"""
core/data_manager.py
---------------------
Persistence layer for the QC program.

Two modes, auto-selected:

1) GITHUB MODE (production — same pattern as HVMS / Send-Out System):
   Reads/writes JSON files through the GitHub Contents API using
   st.secrets["github_token"] / ["github_repo"] / ["github_branch"].
   Uses the file SHA for conditional updates and retries once on a 409
   (someone else wrote in between) by re-fetching the SHA — same idea as
   the Send-Out System's retry-on-409 handling.

2) LOCAL MODE (dev/testing over Termux without touching GitHub):
   If github secrets are not configured, falls back to plain JSON files
   under ./data/. Lets you test the whole app offline before wiring it to
   your data repo.

Storage layout (mirrors HVMS's monthly-partition idea, schema-lite):
  test_definitions.json               -> all TestDefinition configs (small, rarely changes)
  qc_records_YYYY-MM.json             -> QCRecords for that month (append-heavy)

Where those files physically live depends on the mode:
  GitHub mode -> <data repo>/data/<file>     (DATA_DIR_PREFIX, unchanged from v1.0
                                             so existing data repos keep working)
  Local mode  -> <this repo>/data/<file>     (matches .gitignore's data/*.json)

Before Dec 2026 the logical paths already started with "data/", so local mode
wrote to ./data/data/ — outside .gitignore, and invisible to the documented
./data/ location. Fixed by keeping the logical paths bare and prefixing only
the GitHub path.

Only JSON, base64-encoded for GitHub Contents API as required by GitHub.
"""

import base64
import datetime as dt
import json
import os
import time
from typing import Any, Dict, List, Optional

import requests
import streamlit as st

from core.date_utils import lab_now, lab_today
from core.date_utils import last_n_months, months_between  # noqa: F401  (re-exported for pages)

GITHUB_API = "https://api.github.com"
LOCAL_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

# Folder inside the GitHub DATA repo that holds the JSON files. Kept as "data/"
# so existing data repos (and their history) keep working unchanged.
DATA_DIR_PREFIX = "data/"


def _gh_path(rel_path: str) -> str:
    """Map a logical file name to its path inside the GitHub data repo."""
    return f"{DATA_DIR_PREFIX}{rel_path}"


# NOTE: last_n_months / months_between now live in core/date_utils.py
# (pure functions, unit tested there) and are imported above so existing
# call sites like `data_manager.last_n_months(...)` still work unchanged.


def _github_configured() -> bool:
    try:
        return bool(st.secrets.get("github_token")) and bool(st.secrets.get("github_repo"))
    except Exception:
        return False


def _headers() -> Dict[str, str]:
    return {
        "Authorization": f"token {st.secrets['github_token']}",
        "Accept": "application/vnd.github+json",
    }


def _repo() -> str:
    return st.secrets["github_repo"]


def _branch() -> str:
    return st.secrets.get("github_branch", "main")


# ---------------------------------------------------------------------------
# Low-level GitHub Contents API helpers
# ---------------------------------------------------------------------------

class StorageError(RuntimeError):
    """GitHub could not be reached, or refused the request; the text says why."""


def _call(method: str, url: str, **kw) -> requests.Response:
    """One GitHub request. No connection -> StorageError in plain words."""
    try:
        return getattr(requests, method)(url, **kw)
    except requests.RequestException as e:
        # A save that timed out may still have reached GitHub, so never say "not saved".
        raise StorageError("مفيش اتصال بـGitHub دلوقتي" + (
            " – مش مؤكد إن الحفظ تم، راجع QC History قبل ما تعيد" if method == "put" else "")) from e


def _check(resp) -> None:
    code = resp.status_code
    if code < 400:
        return
    why = {401: "التوكن منتهي أو غلط (github_token في الـSecrets)",
           403: "GitHub رفض الدخول: صلاحية التوكن، أو عدد الطلبات زاد (جرّب بعد دقايق)",
           429: "عدد الطلبات على GitHub زاد، جرّب بعد دقايق"}.get(code, f"GitHub رد بخطأ {code}")
    raise StorageError(why)


def _gh_get_file(path: str) -> Optional[Dict[str, Any]]:
    """Returns {"content": dict_or_list, "sha": str} or None if the file doesn't exist yet."""
    url = f"{GITHUB_API}/repos/{_repo()}/contents/{path}"
    resp = _call("get", url, headers=_headers(), params={"ref": _branch()}, timeout=15)
    if resp.status_code == 404:
        return None
    _check(resp)
    payload = resp.json()
    if payload.get("content"):
        raw = base64.b64decode(payload["content"]).decode("utf-8")
    else:
        # Above 1 MB the Contents API answers with an EMPTY content (about 1,000 results in a
        # month): every page then failed to open. Ask for the same file as raw text.
        big = _call("get", url, headers={**_headers(), "Accept": "application/vnd.github.raw+json"},
                           params={"ref": _branch()}, timeout=30)
        _check(big)
        raw = big.content.decode("utf-8")
    return {"content": json.loads(raw), "sha": payload["sha"]}


def _gh_put_file(path: str, data: Any, message: str, sha: Optional[str]) -> None:
    url = f"{GITHUB_API}/repos/{_repo()}/contents/{path}"
    body = {
        "message": message,
        "content": base64.b64encode(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")).decode("ascii"),
        "branch": _branch(),
    }
    if sha:
        body["sha"] = sha
    resp = _call("put", url, headers=_headers(), json=body, timeout=15)
    # 422 = the file was created by someone else since it was read (no sha sent)
    if resp.status_code == 409 or (resp.status_code == 422 and not sha):
        raise _ConflictError()
    _check(resp)


class _ConflictError(Exception):
    pass


@st.cache_data(ttl=60, show_spinner=False, max_entries=60)
def _gh_get_cached(repo: str, branch: str, path: str) -> Optional[Dict[str, Any]]:
    return _gh_get_file(path)


@st.cache_data(ttl=60, show_spinner=False, max_entries=4)
def _gh_list_cached(repo: str, branch: str, folder: str) -> Dict[str, str]:
    """{file name: sha} of a folder of the data repo ({} when it is not there yet)."""
    resp = _call("get", f"{GITHUB_API}/repos/{repo}/contents/{folder}", headers=_headers(),
                 params={"ref": branch}, timeout=15)
    if resp.status_code == 404:
        return {}
    _check(resp)
    return {f["name"]: f["sha"] for f in resp.json() if f.get("type") == "file"}


@st.cache_data(show_spinner=False, max_entries=40)
def _gh_get_version(repo: str, branch: str, path: str, sha: str) -> Any:
    """A file as it was when its sha was listed: a past month is downloaded once, and again only
    after somebody changed it (a CAPA was closed)."""
    got = _gh_get_file(path)
    return got["content"] if got else None


def refresh_reads() -> None:
    """Forget cached reads. QC Entry calls it when "Evaluate & Save" is pressed, so the
    verdict always sees what another phone saved a second ago."""
    _gh_get_cached.clear()
    _gh_list_cached.clear()


def _gh_read_or_default(path: str, default: Any) -> Any:
    # For DISPLAY only: every tick or typed number on a page re-read all the month files.
    # Writing never uses this copy (_gh_write_with_retry fetches a fresh one).
    try:
        got = _gh_get_cached(_repo(), _branch(), path)
    except StorageError as exc:
        st.error(f"⛔ البيانات مش قادرة تتفتح: {exc}")
        st.stop()
    return got["content"] if got else default


def _gh_write_with_retry(path: str, mutate_fn, message: str, max_retries: int = 3) -> Any:
    """
    Read-modify-write with retry on conflict, mirroring the Send-Out System's
    retry-on-409 pattern:
      1. fetch current content + sha
      2. apply mutate_fn(content) -> new_content
      3. try to PUT with that sha
      4. on 409, re-fetch and retry
    """
    last_err = None
    for attempt in range(max_retries):
        got = _gh_get_file(path)
        content = got["content"] if got else None
        sha = got["sha"] if got else None
        new_content = mutate_fn(content)
        try:
            _gh_put_file(path, new_content, message, sha)
            refresh_reads()
            return new_content
        except _ConflictError as e:
            last_err = e
            time.sleep(0.4 * (attempt + 1))
            continue
    raise StorageError(f"Could not write {path} after {max_retries} retries (conflicts).") from last_err


# ---------------------------------------------------------------------------
# Local-mode helpers
# ---------------------------------------------------------------------------

def _local_path(rel_path: str) -> str:
    return os.path.join(LOCAL_DATA_DIR, rel_path)


def _local_read_or_default(rel_path: str, default: Any) -> Any:
    p = _local_path(rel_path)
    if not os.path.exists(p):
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def _local_write(rel_path: str, data: Any) -> None:
    p = _local_path(rel_path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Public API — test definitions
# ---------------------------------------------------------------------------

TESTS_PATH = "test_definitions.json"


def load_test_definitions() -> Dict[str, Any]:
    default = {"tests": {}}
    if _github_configured():
        return _gh_read_or_default(_gh_path(TESTS_PATH), default)
    return _local_read_or_default(TESTS_PATH, default)


def save_test_definition(test_dict: Dict[str, Any], commit_message: str) -> None:
    def mutate(content):
        content = content or {"tests": {}}
        content.setdefault("tests", {})[test_dict["test_id"]] = test_dict
        return content

    if _github_configured():
        _gh_write_with_retry(_gh_path(TESTS_PATH), mutate, commit_message)
    else:
        current = _local_read_or_default(TESTS_PATH, {"tests": {}})
        current = mutate(current)
        _local_write(TESTS_PATH, current)


# ---------------------------------------------------------------------------
# Public API — QC records (monthly partitioned)
# ---------------------------------------------------------------------------

def _month_path(yyyymm: str) -> str:
    """Logical (local-relative) path of one month's QC partition."""
    return f"qc_records_{yyyymm}.json"


def load_qc_records(yyyymm: str) -> List[Dict[str, Any]]:
    default: Dict[str, Any] = {"records": []}
    path = _month_path(yyyymm)
    if _github_configured():
        content = _gh_read_or_default(_gh_path(path), default)
    else:
        content = _local_read_or_default(path, default)
    return content.get("records", [])


def load_past_records(before_month: str, max_months: int = 12) -> List[Dict[str, Any]]:
    """Every saved result of the months before `before_month` (YYYY-MM), up to `max_months` back.
    Only the months that have a file are read, so the home page can show what is still open."""
    wanted = last_n_months(max_months + 1, f"{before_month}-01")[1:]
    out: List[Dict[str, Any]] = []
    if not _github_configured():
        for m in wanted:
            out.extend(load_qc_records(m))
        return out
    try:
        files = _gh_list_cached(_repo(), _branch(), DATA_DIR_PREFIX.rstrip("/"))
        for m in wanted:
            sha = files.get(_month_path(m))
            if sha:
                content = _gh_get_version(_repo(), _branch(), _gh_path(_month_path(m)), sha)
                out.extend((content or {}).get("records", []))
    except StorageError as exc:
        st.error(f"⛔ البيانات مش قادرة تتفتح: {exc}")
        st.stop()
    return out


def load_qc_records_range(months: List[str]) -> List[Dict[str, Any]]:
    """Convenience: load and concatenate several YYYY-MM partitions."""
    out: List[Dict[str, Any]] = []
    for m in months:
        out.extend(load_qc_records(m))
    return out


def load_qc_records_by_month(months: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """Load each month partition exactly ONCE, keyed by YYYY-MM.

    In GitHub mode every `load_qc_records` call is an HTTP round-trip, and the
    report/Sigma pages ask for overlapping windows (e.g. 6 months of Sigma and
    12 months of trend) — the same file was being downloaded twice, which is
    seconds of waiting on every render. Callers slice this dict instead.
    """
    return {m: load_qc_records(m) for m in dict.fromkeys(months)}


class DuplicateRunError(RuntimeError):
    """The same branch / test / date / run / level is already stored."""


def _natural_key(r: Dict[str, Any]) -> tuple:
    return (r.get("branch"), r.get("test_id"), r.get("date"), r.get("run_number"), r.get("level_id"))


def append_qc_records(yyyymm: str, new_records: List[Dict[str, Any]], commit_message: str) -> None:
    path = _month_path(yyyymm)

    def mutate(content):
        content = content or {"records": []}
        content.setdefault("records", [])
        # Checked again here, on the copy being written: two phones saving the same run at the
        # same moment both pass the page's check, and the run was stored twice.
        taken = {_natural_key(r) for r in content["records"]}
        clash = [r.get("control_name", r["level_id"]) for r in new_records if _natural_key(r) in taken]
        if clash:
            raise DuplicateRunError(f"this run was just saved by someone else ({', '.join(clash)})")
        content["records"].extend(new_records)
        return content

    if _github_configured():
        _gh_write_with_retry(_gh_path(path), mutate, commit_message)
    else:
        current = _local_read_or_default(path, {"records": []})
        current = mutate(current)
        _local_write(path, current)


def update_qc_record(
    yyyymm: str, record_id: str, patch: Dict[str, Any], commit_message: str, actor: str = "Unknown"
) -> None:
    """Used for CAPA notes / investigation follow-up on an existing record.

    Never silently overwrites: for every field in `patch` whose value
    actually changes, an entry is appended to the record's `audit_events`
    list (timestamp, actor, field, old_value, new_value) before the patch
    is applied. This gives a real audit trail instead of losing the
    previous value the moment someone edits a CAPA note.
    """
    path = _month_path(yyyymm)

    def mutate(content):
        content = content or {"records": []}
        for r in content.get("records", []):
            if r["id"] == record_id:
                audit = r.setdefault("audit_events", [])
                for key, new_val in patch.items():
                    old_val = r.get(key)
                    if old_val != new_val:
                        audit.append({
                            "timestamp": lab_now().isoformat(),
                            "actor": actor,
                            "field": key,
                            "old_value": old_val,
                            "new_value": new_val,
                        })
                r.update(patch)
        return content

    if _github_configured():
        _gh_write_with_retry(_gh_path(path), mutate, commit_message)
    else:
        current = _local_read_or_default(path, {"records": []})
        current = mutate(current)
        _local_write(path, current)


def find_existing_record(
    test_id: str, level_id: str, branch: str, date: str, run_number: int
) -> Optional[Dict[str, Any]]:
    """Exact-match lookup used to block duplicate QC submissions (same
    branch + test + level + date + run entered twice, e.g. a double-click
    on Save). Only checks the relevant month partition."""
    for r in load_qc_records(date[:7]):
        if (r["test_id"] == test_id and r["level_id"] == level_id and r["branch"] == branch
                and r["date"] == date and r["run_number"] == run_number):
            return r
    return None


def is_before_run(rec: Dict[str, Any], before_date: Optional[str], before_run: Optional[int]) -> bool:
    """True if `rec` was run strictly before (before_date, before_run).
    With no before_run, every run on before_date counts as 'not before'."""
    if before_date is None:
        return True
    if rec["date"] != before_date:
        return rec["date"] < before_date
    return before_run is not None and int(rec["run_number"]) < int(before_run)


def records_on_date(test_id: str, branch: str, date: str) -> Dict[int, List[Dict[str, Any]]]:
    """{run number: its records} already saved for this test/branch on this date, in run order."""
    runs: Dict[int, List[Dict[str, Any]]] = {}
    for r in load_qc_records(date[:7]):
        if r["test_id"] == test_id and r["branch"] == branch and r["date"] == date:
            runs.setdefault(int(r["run_number"]), []).append(r)
    return dict(sorted(runs.items()))


def runs_on_date(test_id: str, branch: str, date: str) -> List[int]:
    """Run numbers already saved for this test/branch on this date (any level)."""
    return list(records_on_date(test_id, branch, date))


def later_runs_to_review(test_id: str, branch: str, date: str, run_number: int) -> List[Dict[str, Any]]:
    """Later runs whose saved verdict no longer matches the history, after a result of (date, run)
    was added, corrected or deleted. See run_assembly.later_runs_affected."""
    from core.run_assembly import later_runs_affected
    start = (dt.date.fromisoformat(date) - dt.timedelta(days=365)).isoformat()
    pool = [r for r in load_qc_records_range(months_between(start, lab_today().isoformat()))
            if r["test_id"] == test_id and r["branch"] == branch]
    return later_runs_affected(pool, date, int(run_number))


def delete_qc_record(yyyymm: str, record_id: str, reason: str, commit_message: str,
                     actor: str = "Unknown") -> None:
    """Remove ONE wrongly entered result. The removed record is kept in the
    same month file under `deleted_records` (who / when / why), never lost."""
    path = _month_path(yyyymm)

    def mutate(content):
        content = content or {"records": []}
        keep, gone = [], []
        for r in content.get("records", []):
            (gone if r["id"] == record_id else keep).append(r)
        content["records"] = keep
        for r in gone:
            content.setdefault("deleted_records", []).append({
                "deleted_at": lab_now().isoformat(), "deleted_by": actor,
                "reason": reason, "record": r,
            })
        return content

    if _github_configured():
        _gh_write_with_retry(_gh_path(path), mutate, commit_message)
    else:
        current = _local_read_or_default(path, {"records": []})
        _local_write(path, mutate(current))


def update_qc_records(yyyymm: str, patches: Dict[str, Dict[str, Any]], commit_message: str,
                      actor: str = "Unknown") -> None:
    """Patch several records of one month in ONE write (e.g. a corrected
    result plus the re-computed verdicts of the other levels of that run).
    Every changed field is added to the record's audit trail."""
    path = _month_path(yyyymm)

    def mutate(content):
        content = content or {"records": []}
        now = lab_now().isoformat()
        for r in content.get("records", []):
            patch = patches.get(r["id"])
            if not patch:
                continue
            audit = r.setdefault("audit_events", [])
            for key, new_val in patch.items():
                if r.get(key) != new_val:
                    audit.append({"timestamp": now, "actor": actor, "field": key,
                                  "old_value": r.get(key), "new_value": new_val})
            r.update(patch)
        return content

    if _github_configured():
        _gh_write_with_retry(_gh_path(path), mutate, commit_message)
    else:
        current = _local_read_or_default(path, {"records": []})
        _local_write(path, mutate(current))


def load_qc_history_for_level(
    test_id: str,
    level_id: str,
    branch: str,
    before_date: Optional[str] = None,
    before_run: Optional[int] = None,
    min_points: int = 15,
    max_months_back: int = 36,
    max_empty_streak: int = 6,
) -> List[Dict[str, Any]]:
    """
    Load enough QC history for one exact (test, level, branch) to safely
    evaluate every Westgard rule the engine supports — including 12x / 7T,
    which need up to 12 prior points. A fixed "last 3 calendar months"
    window silently under-counts for low-frequency analytes (e.g. a test
    run only a few times a month could take most of a year to reach 10
    points). Instead this walks backward month by month, filtering
    strictly by branch + level, accumulating matches until either:
      - `min_points` matching records have been collected, or
      - `max_months_back` months have been scanned, or
      - `max_empty_streak` consecutive months had zero matches (assume QC
        simply wasn't running that far back, to avoid scanning years of
        empty files for a brand-new test).
    Returns records sorted chronologically (oldest first) — ready to feed
    straight into the Westgard engine as `history`.

    Only results STRICTLY BEFORE the run being evaluated are returned:
    date < before_date, or the same date with run_number < before_run.
    (Before Dec 2026 `before_date` only chose which months to read, so a
    backdated entry was judged against later results of the same month.)
    When `before_date` is None nothing is cut off (today's view).
    """
    ref = before_date or lab_today().isoformat()
    collected: List[Dict[str, Any]] = []
    empty_streak = 0

    for yyyymm in last_n_months(max_months_back, ref):
        matched = [
            r for r in load_qc_records(yyyymm)
            if r["test_id"] == test_id and r["level_id"] == level_id and r["branch"] == branch
            and is_before_run(r, before_date, before_run)
        ]
        if matched:
            collected.extend(matched)
            empty_streak = 0
        else:
            empty_streak += 1

        if len(collected) >= min_points or empty_streak >= max_empty_streak:
            break

    collected.sort(key=lambda r: (r["date"], r["run_number"]))
    return collected


def load_qc_history_for_levels(
    test_id: str,
    level_ids: List[str],
    branch: str,
    before_date: Optional[str] = None,
    before_run: Optional[int] = None,
    min_points: int = 15,
    max_months_back: int = 36,
    max_empty_streak: int = 6,
) -> Dict[str, List[Dict[str, Any]]]:
    """`load_qc_history_for_level` for several levels in ONE backward scan.

    QC Entry needs the history of every control level of a test on each
    render; calling the single-level loader per level re-downloaded the same
    month files once per level. Each month is now read once and filtered per
    level. Per-level results are identical to the single-level loader.
    """
    ref = before_date or lab_today().isoformat()
    collected: Dict[str, List[Dict[str, Any]]] = {lid: [] for lid in level_ids}
    empty_streak = 0

    for yyyymm in last_n_months(max_months_back, ref):
        month_records = load_qc_records(yyyymm)
        any_match = False
        for level_id in level_ids:
            matched = [
                r for r in month_records
                if r["test_id"] == test_id and r["level_id"] == level_id and r["branch"] == branch
                and is_before_run(r, before_date, before_run)
            ]
            if matched:
                collected[level_id].extend(matched)
                any_match = True
        empty_streak = 0 if any_match else empty_streak + 1

        if all(len(v) >= min_points for v in collected.values()) or empty_streak >= max_empty_streak:
            break

    for level_id, recs in collected.items():
        recs.sort(key=lambda r: (r["date"], r["run_number"]))
    return collected


def storage_mode() -> str:
    return "GitHub" if _github_configured() else "Local (offline/dev)"
