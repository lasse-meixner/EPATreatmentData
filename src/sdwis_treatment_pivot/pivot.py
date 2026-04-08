"""
Core pivot logic: collapse SDWIS treatment submissions to process instances,
resolve missing LAST_REPORTED_DATE values, and expand to quarterly timelines.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd


__all__ = ["build_instance_panel"]


# ─── Constants ──────────────────────────────────────────────────────

QUARTER_END = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}

INSTANCE_KEY = [
    "PWSID",
    "FACILITY_ID",
    "TREATMENT_ID",
    "TREATMENT_PROCESS_CODE",
    "TREATMENT_OBJECTIVE_CODE",
]

REQUIRED_COLUMNS = {
    *INSTANCE_KEY,
    "FIRST_REPORTED_DATE",
    "LAST_REPORTED_DATE",
    "SUBMISSIONYEAR",
    "SUBMISSIONQUARTER",
    "FACILITY_ACTIVITY",
}

# Optional metadata columns: carried through to output if present
METADATA_COLUMNS = [
    "FACILITY_ACTIVITY",
    "PWS_ACTIVITY",
    "PWS_TYPE_CODE",
    "GW_SW_CODE",
    "TREATMENT_PROCESS",
]


# ─── Helpers ────────────────────────────────────────────────────────

def _submission_end_date(year: pd.Series, quarter: pd.Series) -> pd.Series:
    """Convert (year, quarter) columns to quarter-end Timestamps."""
    return pd.to_datetime(
        year.astype(str) + "-" + quarter.map(QUARTER_END)
    )


def _log(msg: str, verbose: bool) -> None:
    if verbose:
        print(msg, file=sys.stderr)


# ─── Public API ─────────────────────────────────────────────────────

def build_instance_panel(
    df: pd.DataFrame,
    *,
    verbose: bool = True,
) -> pd.DataFrame:
    """Build a quarterly instance-level panel from raw SDWIS treatment data.

    Each row in the output represents one (process instance, quarter) with
    resolved start/end dates that account for state-level reporting
    inconsistencies (attrition vs ghost-record paradigms).

    Parameters
    ----------
    df : pd.DataFrame
        Raw SDWIS treatment data. Must contain the columns listed in
        ``REQUIRED_COLUMNS``. Each row = one (process instance, submission
        quarter).
    verbose : bool
        Print progress messages to stderr (default True).

    Returns
    -------
    pd.DataFrame
        One row per (PWSID, FACILITY_ID, TREATMENT_ID,
        TREATMENT_PROCESS_CODE, TREATMENT_OBJECTIVE_CODE, quarter).

    Raises
    ------
    ValueError
        If required columns are missing from the input.
    """
    # ── Validate input ──────────────────────────────────────────────
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(
            f"Input DataFrame is missing required columns: {sorted(missing)}"
        )

    # Work on a copy so we never mutate the caller's DataFrame
    df = df.copy()
    _log(f"  {len(df):,} rows, {df['PWSID'].nunique():,} PWSIDs loaded.", verbose)

    # ── Step 0: Compute submission quarter-end date ─────────────────
    df["submission_end"] = _submission_end_date(
        df["SUBMISSIONYEAR"], df["SUBMISSIONQUARTER"]
    )

    # ── Step 1: Collapse to process instances ───────────────────────
    _log("Collapsing to process instances ...", verbose)

    # For each instance, take values from the latest submission
    df_sorted = df.sort_values("submission_end")
    latest = df_sorted.groupby(INSTANCE_KEY, sort=False).last()

    # Determine which metadata columns are present
    keep_cols = ["FIRST_REPORTED_DATE", "LAST_REPORTED_DATE", "submission_end"]
    keep_cols += [c for c in METADATA_COLUMNS if c in df.columns]
    instances = latest[keep_cols].copy()

    # Override LAST_REPORTED_DATE: take the max across ALL submissions
    max_last = (
        df.groupby(INSTANCE_KEY, sort=False)["LAST_REPORTED_DATE"]
        .max()
    )
    instances["max_last_reported"] = max_last

    # Check if ANY submission had a non-NaT LAST_REPORTED_DATE
    has_any_date = (
        df.dropna(subset=["LAST_REPORTED_DATE"])
        .groupby(INSTANCE_KEY, sort=False)
        .size()
        .rename("n_with_date")
    )
    instances = instances.join(has_any_date, how="left")
    instances["n_with_date"] = instances["n_with_date"].fillna(0).astype(int)

    instances = instances.reset_index()
    _log(f"  {len(instances):,} process instances.", verbose)

    # ── Step 2: Resolve NaT end_date ────────────────────────────────
    _log("Classifying NaT groups ...", verbose)

    always_nat = instances["n_with_date"] == 0

    # Default: use max of all LAST_REPORTED_DATE values
    instances["end_date"] = instances["max_last_reported"]

    # Always-NaT + Active facility: fill with latest submission quarter end
    active_mask = instances["FACILITY_ACTIVITY"] == "Active"
    fill_mask = always_nat & active_mask
    instances.loc[fill_mask, "end_date"] = instances.loc[fill_mask, "submission_end"]

    # Always-NaT + Inactive: check whether the facility was *ever* active
    currently_inactive = ~active_mask
    candidate_keys = (
        instances.loc[always_nat & currently_inactive, INSTANCE_KEY]
        .drop_duplicates()
    )
    nat_inactive_raw = df.merge(candidate_keys, on=INSTANCE_KEY, how="inner")

    ever_active = (
        nat_inactive_raw.groupby(INSTANCE_KEY)["FACILITY_ACTIVITY"]
        .apply(lambda x: (x == "Active").any())
        .rename("ever_active")
        .reset_index()
    )
    last_active_end = (
        nat_inactive_raw[nat_inactive_raw["FACILITY_ACTIVITY"] == "Active"]
        .groupby(INSTANCE_KEY)["submission_end"]
        .max()
        .rename("last_active_end")
        .reset_index()
    )
    instances = instances.merge(ever_active, on=INSTANCE_KEY, how="left")
    instances = instances.merge(last_active_end, on=INSTANCE_KEY, how="left")

    # Left merge introduces NaN → object dtype; cast back to bool so that
    # the ~ (bitwise NOT) operator works correctly. Without this, Python's
    # bool.__invert__ delegates to int.__invert__, giving ~True = -2 (truthy).
    instances["ever_active"] = instances["ever_active"].fillna(False).astype(bool)

    # Always-NaT + currently Inactive + was ever Active:
    # use last active submission as end_date
    was_active_mask = (
        always_nat & currently_inactive & instances["ever_active"]
    )
    instances.loc[was_active_mask, "end_date"] = instances.loc[
        was_active_mask, "last_active_end"
    ]

    # Tag each instance with the strategy used
    instances["end_date_strategy"] = "last_reported_date"
    instances.loc[fill_mask, "end_date_strategy"] = "nat_active"
    instances.loc[was_active_mask, "end_date_strategy"] = "nat_inactive_recovered"

    # Always-NaT + never Active: exclude (true dead ghost records)
    exclude_mask = (
        always_nat & currently_inactive & ~instances["ever_active"]
    )
    n_excluded = exclude_mask.sum()
    instances = instances[~exclude_mask].copy()

    _log(
        f"  Filled {fill_mask.sum():,} always-NaT + Active instances "
        f"with submission end.",
        verbose,
    )
    _log(
        f"  Recovered {was_active_mask.sum():,} always-NaT inactive instances "
        f"via last-active-submission date.",
        verbose,
    )
    _log(f"  Excluded {n_excluded:,} always-NaT + never-active instances.", verbose)

    # Use FIRST_REPORTED_DATE as start
    instances["start_date"] = instances["FIRST_REPORTED_DATE"]

    # Drop rows where dates are still invalid
    bad = instances["start_date"].isna() | instances["end_date"].isna()
    if bad.any():
        _log(
            f"  Dropping {bad.sum():,} instances with remaining NaT dates.", verbose
        )
        instances = instances[~bad].copy()

    # Clamp: if end_date < start_date, set end_date = start_date
    flipped = instances["end_date"] < instances["start_date"]
    if flipped.any():
        _log(
            f"  Clamping {flipped.sum():,} instances where end_date < start_date.",
            verbose,
        )
        instances.loc[flipped, "end_date"] = instances.loc[flipped, "start_date"]

    _log(f"  {len(instances):,} instances after cleanup.", verbose)

    # ── Step 3: Expand to quarterly timelines ───────────────────────
    _log("Expanding to quarterly timelines ...", verbose)

    q_starts = instances["start_date"].dt.to_period("Q")
    q_ends = instances["end_date"].dt.to_period("Q")
    n_quarters = ((q_ends - q_starts).apply(lambda x: x.n) + 1).clip(lower=1)

    idx = np.repeat(instances.index, n_quarters)
    expanded = instances.loc[idx].copy()

    offsets = np.concatenate([np.arange(n) for n in n_quarters])
    base_periods = q_starts.loc[idx].values
    quarter_periods = pd.PeriodIndex(base_periods + offsets)
    expanded["quarter"] = quarter_periods.to_timestamp()

    _log(f"  {len(expanded):,} instance-quarter rows.", verbose)

    # ── Step 4: Drop helper columns ─────────────────────────────────
    helper_cols = [
        "max_last_reported",
        "n_with_date",
        "ever_active",
        "last_active_end",
        "submission_end",
        "FIRST_REPORTED_DATE",
        "LAST_REPORTED_DATE",
    ]
    expanded = expanded.drop(
        columns=[c for c in helper_cols if c in expanded.columns]
    )
    expanded = expanded.reset_index(drop=True)

    _log(
        f"Done. {len(expanded):,} rows, {expanded['PWSID'].nunique():,} PWSIDs.",
        verbose,
    )
    _log(
        f"  Quarter range: {expanded['quarter'].min()} – {expanded['quarter'].max()}",
        verbose,
    )
    _log(
        "  end_date_strategy counts:\n"
        + expanded["end_date_strategy"].value_counts().to_string(),
        verbose,
    )

    return expanded
