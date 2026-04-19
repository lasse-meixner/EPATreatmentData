#!/usr/bin/env python3
"""
Aggregate the instance-level treatment panel to PWSID x quarter for
PFAS-relevant treatment technologies.

Stacks on top of the instance panel produced by clean_treatment_panel.py /
sdwis-pivot.  Analogous to chloramine_aggregation.py but for PFAS
technologies plus chloramination and corrosion control.

Output columns per technology:
  n_{tech}_facilities  — count of distinct facilities with that process
  has_{tech}           — binary flag (1 if n >= 1)

Plus:
  any_pfas_tech     — 1 if any of gac/pac/iex/ro/uf is present
  end_date_strategy — least reliable strategy among contributing instances
  state             — two-letter abbreviation from PWSID prefix

Input:  treatment_instances_panel.parquet  (output of clean_treatment_panel.py)
Output: pfas_treatment_panel.parquet
"""
import click
import pandas as pd


# ─── Constants ─────────────────────────────────────────────────────────

FIPS_TO_STATE = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA",
    "08": "CO", "09": "CT", "10": "DE", "11": "DC", "12": "FL",
    "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN",
    "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME",
    "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS",
    "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH",
    "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
    "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI",
    "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI",
    "56": "WY", "66": "GU", "69": "MP", "72": "PR", "78": "VI",
}

# PFAS-relevant treatment process codes
PFAS_PROCESS_CODES = {
    121: "gac",  # Activated Carbon, Granular
    125: "pac",  # Activated Carbon, Powdered
    460: "iex",  # Ion Exchange
    640: "ro",   # Reverse Osmosis
    347: "uf",   # Filtration, Ultrafiltration
}
PFAS_TECHS = list(PFAS_PROCESS_CODES.values())

CHLORAMINE_CODE = 200
CORROSION_OBJECTIVE = "C"

ALL_TECHS = PFAS_TECHS + ["chloramination", "corrosion_inhibition"]

# Reliability ordering: higher rank = less reliable
_STRATEGY_RANK = {
    "last_reported_date": 1,
    "nat_active": 2,
    "nat_inactive_recovered": 3,
}
_RANK_TO_STRATEGY = {v: k for k, v in _STRATEGY_RANK.items()}


# ─── Helpers ───────────────────────────────────────────────────────────

def _facility_counts(df, mask, label):
    """Count distinct facilities per (PWSID, quarter) for rows matching mask."""
    sub = df.loc[mask]
    if sub.empty:
        return pd.Series(dtype="int64", name=f"n_{label}_facilities")
    return (
        sub.groupby(["PWSID", "quarter"])["FACILITY_ID"]
        .nunique()
        .rename(f"n_{label}_facilities")
    )


# ─── CLI ───────────────────────────────────────────────────────────────

@click.command()
@click.option(
    "--input-path",
    required=True,
    type=click.Path(exists=True),
    help="Instance-level panel parquet (output of sdwis-pivot).",
)
@click.option(
    "--output-path",
    required=True,
    type=click.Path(),
    help="Output PWSID x quarter PFAS treatment panel.",
)
@click.option(
    "--annual",
    is_flag=True,
    default=False,
    help="Collapse to PWSID x year (max across quarters).",
)
def main(input_path: str, output_path: str, annual: bool):
    """Aggregate instance panel to PWSID x quarter for PFAS technologies."""

    click.echo(f"Loading instance panel from {input_path} ...")
    df = pd.read_parquet(input_path)
    click.echo(f"  {len(df):,} rows, {df['PWSID'].nunique():,} PWSIDs.")

    # ── Per-technology facility counts ──────────────────────────────────

    tech_series = {}

    for code, label in PFAS_PROCESS_CODES.items():
        tech_series[label] = _facility_counts(
            df, df["TREATMENT_PROCESS_CODE"] == code, label
        )

    tech_series["chloramination"] = _facility_counts(
        df, df["TREATMENT_PROCESS_CODE"] == CHLORAMINE_CODE, "chloramination"
    )

    tech_series["corrosion_inhibition"] = _facility_counts(
        df, df["TREATMENT_OBJECTIVE_CODE"] == CORROSION_OBJECTIVE,
        "corrosion_inhibition",
    )

    # ── Per-PWS spine (first to last observed quarter) ─────────────────

    pws_bounds = (
        df.groupby("PWSID")["quarter"]
        .agg(["min", "max"])
        .rename(columns={"min": "q_min", "max": "q_max"})
    )
    spine_rows = []
    for pwsid, row in pws_bounds.iterrows():
        quarters = pd.date_range(row["q_min"], row["q_max"], freq="QS")
        spine_rows.append(
            pd.DataFrame({"PWSID": pwsid, "quarter": quarters})
        )
    spine = pd.concat(spine_rows, ignore_index=True)
    click.echo(f"  Spine: {len(spine):,} PWSID-quarter rows.")

    # ── Join technology counts onto spine ──────────────────────────────

    panel = spine.set_index(["PWSID", "quarter"])
    for tech in ALL_TECHS:
        col = f"n_{tech}_facilities"
        s = tech_series[tech]
        if s.empty:
            panel[col] = 0
        else:
            panel = panel.join(s, how="left")
            panel[col] = panel[col].fillna(0).astype(int)
        panel[f"has_{tech}"] = (panel[col] > 0).astype(int)

    # Composite PFAS flag
    pfas_cols = [f"has_{t}" for t in PFAS_TECHS]
    panel["any_pfas_tech"] = panel[pfas_cols].max(axis=1).astype(int)

    # ── End-date strategy (least reliable across relevant instances) ───

    relevant_mask = (
        df["TREATMENT_PROCESS_CODE"].isin(PFAS_PROCESS_CODES)
        | (df["TREATMENT_PROCESS_CODE"] == CHLORAMINE_CODE)
        | (df["TREATMENT_OBJECTIVE_CODE"] == CORROSION_OBJECTIVE)
    )
    relevant = df.loc[relevant_mask].copy()
    relevant["_rank"] = relevant["end_date_strategy"].map(_STRATEGY_RANK)
    strategy = (
        relevant.groupby(["PWSID", "quarter"])["_rank"]
        .max()
        .map(_RANK_TO_STRATEGY)
        .rename("end_date_strategy")
    )
    panel = panel.join(strategy, how="left")

    panel = panel.reset_index()

    # ── State from PWSID prefix ───────────────────────────────────────

    raw_prefix = panel["PWSID"].str[:2]
    panel["state"] = raw_prefix.map(FIPS_TO_STATE).fillna(raw_prefix)

    panel = panel.sort_values(["PWSID", "quarter"]).reset_index(drop=True)

    # ── Optional annual aggregation ───────────────────────────────────

    if annual:
        click.echo("Aggregating to annual panel ...")
        panel["year"] = panel["quarter"].dt.year

        agg = {f"n_{t}_facilities": "max" for t in ALL_TECHS}
        agg.update({f"has_{t}": "max" for t in ALL_TECHS})
        agg["any_pfas_tech"] = "max"

        panel["_strat_rank"] = panel["end_date_strategy"].map(_STRATEGY_RANK)
        agg["_strat_rank"] = "max"

        panel = (
            panel.groupby(["PWSID", "year", "state"], as_index=False)
            .agg(agg)
        )
        panel["end_date_strategy"] = panel["_strat_rank"].map(_RANK_TO_STRATEGY)
        panel = panel.drop(columns=["_strat_rank"])
        panel = panel.sort_values(["PWSID", "year"]).reset_index(drop=True)

    # ── Summary ───────────────────────────────────────────────────────

    time_col = "year" if annual else "quarter"
    click.echo(
        f"  Panel: {len(panel):,} rows, {panel['PWSID'].nunique():,} PWSIDs."
    )
    click.echo(
        f"  Range: {panel[time_col].min()} to {panel[time_col].max()}"
    )
    click.echo(
        "  end_date_strategy counts:\n"
        + panel["end_date_strategy"].value_counts().to_string()
    )
    for tech in ALL_TECHS:
        n = panel.loc[panel[f"has_{tech}"] == 1, "PWSID"].nunique()
        click.echo(f"  {tech}: {n:,} PWSIDs with >= 1 period of use")

    n_any = panel.loc[panel["any_pfas_tech"] == 1, "PWSID"].nunique()
    click.echo(f"  any_pfas_tech: {n_any:,} PWSIDs")

    panel.to_parquet(output_path, index=False)
    click.echo(f"Saved to {output_path}")


if __name__ == "__main__":
    main()
