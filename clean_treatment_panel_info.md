# Treatment Panel Construction: Submission Presence Alone Is Not Enough

## The problem with "present in submission = active"

The naive approach we mistakenly took so far — treating a process (this the activity happening at a given time at the PWS > PWSID > FACILITY_ID level) as active whenever its row appears in a quarterly SDWIS submission — overcounts active processes because the presence of a process in a given quarter's submission is not (fully) indicative of whether the process is running. Instead, this information is encoded into the `FIRST_REPORTED_DATE` and `LAST_REPORTED_DATE` columns. The database engineered intended that all PWS keep a row for each process they ever ran in each quarterly submission, for example, a chloramination process that ran from 2012Q1-2018Q4 should still show up in the submissions of today, with the appropriate first and last reported information -> if this **were** true, then one would know about the entire history of treatment processes only by looking at any given quarter's submission (the quarterly submissions really then are really just for "historization"). In practice, however, different states' PWS follow different reporting paradigms - and this is not even consistent within states:

**Attrition** (majority of PWS in TX, CA): When a process is discontinued, its rows **sometimes** stop appearing in submissions, **but the time when the row drops out** in later quarters can vary, sometimes immediately, sometimes with a delay.

**Ghost-records** (majority of PWS in IL, MA, LA, FL): Discontinued processes keep appearing in every submission, but with `LAST_REPORTED_DATE` frozen at the discontinuation date. This would be following the database engineers intention.

Again - how a PWS handles a discontinued process is not consistent even within states - IL for example has also 11% attrition, while the remaining 89% of its processes persist indefinitely regardless of whether the process is still running. LA has 28% ghost rows; FL has 12%.

Example: Under the naive approach, a system like **MA4050000 / Facility 26** — whose pH Adjustment and Fluoridation processes were discontinued in 2011 — would be counted as active through 2017Q3 (the last submission containing those rows), six years too long.

## What FIRST_REPORTED_DATE and LAST_REPORTED_DATE actually represent

Luckily, each `(PWSID, FACILITY_ID, TREATMENT_ID)` identifies a **single continuous period** of a treatment process. When a process is discontinued and later restarted, the system assigns a new `TREATMENT_ID` with a new `FIRST_REPORTED_DATE`. So the `TREATMENT_ID` seems to be a reliable key.

-   **TX0010001 / Facility 2870**: Chloramines TID 18361 ran 2005Q4–2014Q1, then TID 27637 started 2019Q1. Without using dates, you'd see continuous chloramine presence 2005–2024 and miss the five-year gap entirely. And restarts are common: 1,761 multi-TID process-groups in TX, 275 in IL.

`FIRST_REPORTED_DATE` is stable within `(PWSID, FACILITY_ID, TREATMENT_ID)` — 0% variance for TX/IL/FL/LA/IA, 0.2% for CA. The 0.2% change here would represent ex-post date corrections: E.g. In 2018, correcting a process start date from e.g. 2014Q1 to 2013Q4.

`LAST_REPORTED_DATE` is usually missing (NaT) for the first submitted row for a new process, and then advances the date with each submission for active processes (so is e.g. 2015-06-30 for submission 2015Q2) and freezes when a process is discontinued. This frozen or current date (in either case, the max(`LAST_REPORTED_DATE`) for the `TREATMENT_ID`) is the info when the process stops. H**owever** there is another problem: the way this is reported **also** is often inconsistent: Sometimes for running processes, this field is simply left as missing (NaT). (You can see what the combination of unintended reporting standards can lead to: A PWS with particular distaste for good data practices could keep submitting an active process, each quarter with `FIRST_REPORTED_DATE` populated but `LAST_REPORTED_DATE` as "NaT" - and then when the process stops, the process simply drops out of the data (attrition). In that case, you never actually see a non-NaT populated `LAST_REPORTED_DATE` for a given `TREATMENT_ID`.

## How to handle the last reported date?

The missingness patterns in `LAST_REPORTED_DATE`  varies quite a lot. Here an overview by state:

| State | Always populated | Always NaT | Notes |
|-------|-----------------|------------|-------|
| IL    | 98%             | 1%         | This is mostly like the engineers intended. |
| TX    | 72%             | 1%         | Most always-NaTs are first-row only processes |
| CA    | 30%             | 19%        | Many entries never get a date (adversarial case mentioned in intro). |
| FL    | 81%             | 18%        | All-NaT are mostly inactive facilities. Key problem cases for chloramine specifically (15 always-NaT groups) |

For IL and TX, `LAST_REPORTED_DATE` seems to be populated in almost all cases - so this one can work with. For always NaT processes, **one needs to make assumptions**. One could perhaps use the presence (~attrition) and/or the facility level `IS_ACTIVE` field as a proxy for if the process is running at a given time. For example: For CA's 464 always-NaT processes, naively filling NaT with the last submitted quarter end date would imply that **we assume that there is perfect attrition**, and that there are no "ghosts" - **if there are, this would introduce a false positive**. I make this assumption:

**KEY ASSUMPTION:** For all NaT processes which are submitted with IS_ACTIVE = TRUE, I take the last entry as the `LAST_REPORTED_DATE`. This assumes no ghost-reporting and perfect attrition for this subset**.** This matters mostly for California and Florida (not for IL & TX - see table above). I am happy to discuss this decision.

With these insights, this is the approach I propose:

## The augmented approach

The script (`clean_treatment_panel.py`) builds the panel in five steps using the instance key `(PWSID, FACILITY_ID, TREATMENT_ID, TREATMENT_PROCESS_CODE, TREATMENT_OBJECTIVE_CODE)`:

1.  **Raw data shape**: Each row = one (process instance, submission quarter). A process active for 10 years has ~40 rows.
    
2.  **Collapse to process instances**: Group by instance key. Take `FIRST_REPORTED_DATE` from the latest submission (most up-to-date) and `max(LAST_REPORTED_DATE)` across all submissions as `end_date`. Result: one row per instance with a `[start_date, end_date]` range.
    
3.  **NaT resolution**: After collapsing, some instances have `end_date = NaT`. Three rules:
    
    -   **Has any non-NaT date** (210,214 instances): use `max(LAST_REPORTED_DATE)` — works for both advancing (active) and frozen (discontinued) dates.
    -   **Always-NaT + Active facility** (66,731 instances): fill with latest submission quarter-end. Genuinely active processes in states that don't populate the field.
    -   **Always-NaT + Inactive facility (latest submission), was ever Active** (N instances): fill `end_date` with the last submission quarter-end where `FACILITY_ACTIVITY = "Active"`. A facility active through e.g. 2017 and then Inactive from 2018 onward has no populated `LAST_REPORTED_DATE`, but the transition point is recoverable from the submission history.
    -   **Always-NaT + never Active** (remaining instances, originally 7,796 total in this bucket): exclude. These are true dead ghost-records SDWIS keeps propagating with no reliable end signal and no evidence of activity (e.g., FL4500225).
4.  **Expand to quarterly timelines**: Each instance's `[start_date, end_date]` becomes one row per overlapping quarter (e.g., 2005Q4–2014Q1 → 34 rows).
    
5.  **Filter and aggregate**: Keep only D-objective (disinfection) rows. Per `(PWSID, quarter)`, count distinct facilities with any D process (`n_D_fac`) and with chloramine (`n_chl_fac`). Compute `chl_share` and `has_chloramine`.
    

## Validation against known cases

| System | Naive (submission presence) | Date-based panel | Ground truth |
|--------|---------------------------|-----------------|--------------|
| TX0010001 | Continuous chloramine 2005–2024 | Gap 2014Q2–2018Q4 (two TIDs) | Chloramines stopped ~2014, restarted ~2019 |
| TX1490002 / Fac 12319 | Hypochlorination active through 2024 | Ends 2018Q4; chloramines start 2019Q1 | Switched processes in 2019 |
| FL4500225 | Active chloramine user | Excluded | Inactive facility, never had real dates |
| MA4050000 / Fac 26 | Active through 2017Q3 | Processes end ~2011Q4 | Discontinued in 2011 per frozen dates |

## Output

The pipeline is split into two scripts:

### Script 1: `clean_treatment_panel.py` → `treatment_instances_panel.parquet`

One row per `(PWSID, FACILITY_ID, TREATMENT_ID, TREATMENT_PROCESS_CODE, TREATMENT_OBJECTIVE_CODE, quarter)` — the same granularity as the raw data, but with the time dimension reflecting the resolved activity window. Key columns:

-   `start_date`, `end_date`: resolved activity window for the process instance
-   `quarter`: quarter-start timestamp for this row
-   `end_date_strategy`: how `end_date` was determined (see below)
-   All original metadata: `FACILITY_ACTIVITY`, `PWS_ACTIVITY`, `PWS_TYPE_CODE`, `GW_SW_CODE`, `TREATMENT_PROCESS`, `is_D`, `is_chloramine`

#### `end_date_strategy` values

| Value | Corresponds to | Meaning |
|---|---|---|
| `"last_reported_date"` | "Has any non-NaT date" | `end_date = max(LAST_REPORTED_DATE)` — most reliable |
| `"nat_active"` | "Always-NaT + Active facility" | `end_date = latest submission quarter-end` |
| `"nat_inactive_recovered"` | "Always-NaT + Inactive, was ever Active" | `end_date = last Active submission end` — least reliable |

### Script 2: `chloramine_aggregation.py` → `treatment_panel.parquet`

Takes `treatment_instances_panel.parquet` as input. Filters to D-objective processes and aggregates to `(PWSID, quarter)`. Covers ~1995Q3–2024Q4 with 1.35M rows across 20,022 PWSIDs. Each row contains:

-   `n_disinfection_facilities`: count of facilities with active disinfection processes
-   `n_chloramine_facilities`: count of facilities with active chloramine (code 200, objective D)
-   `chloramine_share`: `n_chloramine_facilities / n_disinfection_facilities`
-   `has_chloramine`: binary indicator
-   `state`: two-letter state abbreviation (numeric FIPS prefixes in PWSIDs are mapped to abbreviations)
-   `end_date_strategy`: least reliable strategy present among contributing D-objective instances for this row (same three values as above)