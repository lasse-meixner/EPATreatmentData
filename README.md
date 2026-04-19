# SDWIS Treatment Pivot

Build quarterly instance-level panels from raw EPA SDWIS treatment process data, resolving state-level reporting inconsistencies.

Given a table of SDWIS treatment records (one row per process instance per submission quarter), this tool collapses submissions to unique process instances, resolves missing `LAST_REPORTED_DATE` values, and expands each instance into one row per quarter of activity.

## Repository structure

```
EPATreatmentData/
├── .gitignore
├── .python-version
├── pyproject.toml
├── README.md
└── src/
    └── sdwis_treatment_pivot/
        ├── __init__.py     # Core logic: build_instance_panel()
        └── cli.py          # CLI entry point
```

## Installation

Install [uv](https://docs.astral.sh/uv/) if you don't have it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then install dependencies:

```bash
cd EPATreatmentData
uv sync
```

## Usage

### CLI

```bash
uv run sdwis-pivot INPUT_PATH OUTPUT_PATH
```

For example:

```bash
uv run sdwis-pivot data/treatment_records.parquet data/treatment_panel.parquet
```

Pass `-q` / `--quiet` to suppress progress messages:

```bash
uv run sdwis-pivot -q input.parquet output.parquet
```

### Python API

```python
import pandas as pd
from sdwis_treatment_pivot import build_instance_panel

df = pd.read_parquet("treatment_records.parquet")
panel = build_instance_panel(df, verbose=False)
```

## Background: why naive submission presence is wrong

For background information of why this is required over naive parsing of submission fields, read `clean_treatment_panel_info.md`

## Required input format

The input data must contain the following columns. This would be true for the unmodified, or simply filtered, SDWIS source files.

| Column | Type | Description |
|--------|------|-------------|
| `PWSID` | str | Public Water System ID |
| `FACILITY_ID` | int/str | Facility identifier |
| `TREATMENT_ID` | int/str | Treatment instance identifier |
| `TREATMENT_PROCESS_CODE` | int | Numeric treatment process code |
| `TREATMENT_OBJECTIVE_CODE` | str | Treatment objective (e.g. "D" for disinfection) |
| `FIRST_REPORTED_DATE` | datetime | Start date of treatment process |
| `LAST_REPORTED_DATE` | datetime | End/last-report date (may be NaT) |
| `SUBMISSIONYEAR` | int | Year of quarterly submission |
| `SUBMISSIONQUARTER` | int | Quarter of submission (1-4) |
| `FACILITY_ACTIVITY` | str | "Active" or "Inactive" |

Optional metadata columns carried through if present: `PWS_ACTIVITY`, `PWS_TYPE_CODE`, `GW_SW_CODE`, `TREATMENT_PROCESS`.

## Output format

One row per `(PWSID, FACILITY_ID, TREATMENT_ID, TREATMENT_PROCESS_CODE, TREATMENT_OBJECTIVE_CODE, quarter)`:

| Column | Description |
|--------|-------------|
| `PWSID`, `FACILITY_ID`, `TREATMENT_ID`, `TREATMENT_PROCESS_CODE`, `TREATMENT_OBJECTIVE_CODE` | Instance key |
| `start_date` | Resolved activity start (from `FIRST_REPORTED_DATE`) |
| `end_date` | Resolved activity end |
| `quarter` | Quarter-start timestamp for this row |
| `end_date_strategy` | How `end_date` was determined (see table above) |
| *(metadata)* | Any optional metadata columns present in input |