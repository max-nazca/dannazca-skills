"""
prepare_sagemaker_csv.py
------------------------
Reads the Nazca Excel files, merges company-level KPI data,
and outputs a clean CSV ready to upload to S3 / SageMaker Autopilot.

Usage:
    python prepare_sagemaker_csv.py

Outputs:
    sagemaker_dataset.csv   — one row per company, columns = KPIs + metadata
    sagemaker_dataset_info.txt — summary of what was found and what's missing
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# Paths — all relative to this script's directory
# ---------------------------------------------------------------------------

HERE = Path(__file__).parent
SOURCE_DIR = HERE.parent / "source"
OUTPUT_DIR = HERE.parent / "output"

EXCEL_FILES = {
    "followons_v9":   SOURCE_DIR / "nazca3_followons_consolidated_extracted_v9.xlsx",
    "followons_n2":   SOURCE_DIR / "nazca2_followons_consolidated_personalized_final.xlsx",
    "gur_metrics":    SOURCE_DIR / "gur_metrics_calculated_updated.xlsx",
    "gur_sec":        SOURCE_DIR / "gur_sec_companies_formatted.xlsx",
}

OUT_CSV  = OUTPUT_DIR / "sagemaker_dataset.csv"
OUT_INFO = OUTPUT_DIR / "sagemaker_dataset_info.txt"

# ---------------------------------------------------------------------------
# GUR variables we care about as ML features (45-variable framework)
# These are the column names we'll look for across all sheets.
# ---------------------------------------------------------------------------

GUR_FEATURE_COLS = [
    # Survival (G)
    "runway_months", "net_burn_usd_m", "burn_multiple",
    "revenue_qoq_growth", "nrr", "top3_customer_share",
    "milestones_hit_rate", "c_level_turnover_12m",
    "dso_days", "downround_risk_proxy",
    "legal_litigation_count_24m", "regulatory_fines_usd_24m",
    "regulated_revenue_share", "jurisdiction_risk_score",
    "substitution_risk_score", "negative_press_events_12m",
    "trust_compliance_incidents_24m", "founder_controversy_flag",
    "key_person_risk_score",
    # Unpriced Upside (U)
    "comparable_exits_36m", "active_acquirers_24m",
    "multiple_gap_vs_peer_p90", "sector_cycle_position_score",
    "market_growth_cagr_3y", "pricing_power_index",
    "gross_margin", "cac_payback_m", "ltv_cac",
    "binary_dependency_flag", "cap_intensity", "nps_score",
    "founder_track_record_score", "founder_talent_magnet_score",
    # Realizability (R)
    "pref_overhang_ratio", "participating_flag", "senior_debt_ratio",
    "need_to_raise_ratio", "ownership_resilience", "exit_path_score",
    "governance_exit_score", "contracts_audited_flag",
    "ip_ownership_clarity_score", "buyer_universe_depth",
    "brand_strength_index", "syndicate_trust_score",
]

# Deal / outcome columns useful as features or potential targets
DEAL_COLS = [
    "amount_raised_usd", "valuation_cap_usd",
    "nazca_investment_usd", "nazca_stake_pct",
]

ID_COLS = ["company", "fund", "stage", "memo_date", "round"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalise_col(name: str) -> str:
    """Lowercase and strip column names for fuzzy matching."""
    return str(name).strip().lower().replace(" ", "_").replace("-", "_")


def _load_sheet(path: Path, sheet: str) -> pd.DataFrame | None:
    """Load one sheet, return None if it fails."""
    try:
        df = pd.read_excel(path, sheet_name=sheet, engine="openpyxl")
        df.columns = [_normalise_col(c) for c in df.columns]
        return df
    except Exception as e:
        print(f"  WARNING: could not read {path.name}[{sheet}]: {e}")
        return None


def _preview(df: pd.DataFrame, label: str, n: int = 3) -> None:
    print(f"\n--- {label} ---")
    print(f"  Shape: {df.shape}")
    print(f"  Columns: {list(df.columns)}")
    if len(df):
        print(f"  Sample row:\n    {df.iloc[0].dropna().to_dict()}")


def _find_company_col(df: pd.DataFrame) -> str | None:
    """Return the name of the company identifier column."""
    for candidate in ("company", "company_name", "empresa", "nombre"):
        if candidate in df.columns:
            return candidate
    return None


# ---------------------------------------------------------------------------
# Step 1: Inspect and load all Excel files
# ---------------------------------------------------------------------------

def load_all_sources() -> dict[str, pd.DataFrame]:
    """Load GUR_Data (or equivalent) from each Excel file."""
    sources: dict[str, pd.DataFrame] = {}

    for key, path in EXCEL_FILES.items():
        if not path.exists():
            print(f"MISSING file: {path.name} — skipping")
            continue

        print(f"\nReading: {path.name}")
        xl = pd.ExcelFile(path, engine="openpyxl")
        print(f"  Sheets found: {xl.sheet_names}")

        # Prefer GUR_Data sheet; fall back to first sheet
        sheet = "GUR_Data" if "GUR_Data" in xl.sheet_names else xl.sheet_names[0]
        df = _load_sheet(path, sheet)
        if df is not None and len(df) > 0:
            _preview(df, f"{key} / {sheet}")
            sources[key] = df

    return sources


# ---------------------------------------------------------------------------
# Step 2: Merge into one company-level table
# ---------------------------------------------------------------------------

def merge_sources(sources: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """
    Combine all sources into a single company-level DataFrame.
    If multiple sources have the same company, prefer the one with more
    non-null GUR variables (fill gaps from other sources).
    """
    if not sources:
        raise ValueError("No source files could be loaded. Check the Excel paths.")

    parts: list[pd.DataFrame] = []

    for key, df in sources.items():
        comp_col = _find_company_col(df)
        if comp_col is None:
            print(f"  WARNING: no company column in {key}, skipping merge")
            continue

        # Normalise company column name to 'company'
        df = df.rename(columns={comp_col: "company"})
        df["_source"] = key
        parts.append(df)

    if not parts:
        raise ValueError("No usable source dataframes after company-column check.")

    combined = pd.concat(parts, ignore_index=True, sort=False)

    # Identify all feature columns actually present
    present_features = [c for c in GUR_FEATURE_COLS + DEAL_COLS if c in combined.columns]
    present_ids = [c for c in ID_COLS if c in combined.columns]

    keep_cols = ["company", "_source"] + present_ids + present_features
    keep_cols = list(dict.fromkeys(keep_cols))  # deduplicate, preserve order
    combined = combined[[c for c in keep_cols if c in combined.columns]]

    # Per-company: collapse multiple rows by taking the first non-null value per column
    # (keeps the row with the most data for each company)
    combined["company"] = combined["company"].astype(str).str.strip()
    combined = combined[combined["company"].str.lower() != "nan"]

    def _first_notnull(series: pd.Series):
        val = series.dropna()
        return val.iloc[0] if len(val) else None

    merged = combined.groupby("company", sort=False).agg(_first_notnull).reset_index()

    return merged


# ---------------------------------------------------------------------------
# Step 3: Report fill rates and suggest target columns
# ---------------------------------------------------------------------------

def report(df: pd.DataFrame, info_path: Path) -> None:
    lines: list[str] = []

    lines.append("=== SageMaker Dataset Summary ===\n")
    lines.append(f"Total companies: {len(df)}")
    lines.append(f"Total columns:   {len(df.columns)}\n")

    lines.append("--- Column fill rates ---")
    for col in df.columns:
        filled = df[col].notna().sum()
        pct = filled / len(df) * 100 if len(df) else 0
        bar = "#" * int(pct / 5)
        lines.append(f"  {col:<40} {filled:>3}/{len(df)}  {pct:5.1f}%  {bar}")

    lines.append("\n--- Columns with >=50% fill (usable as ML features) ---")
    usable = [c for c in df.columns if df[c].notna().mean() >= 0.5 and c not in ("company", "_source")]
    for c in usable:
        lines.append(f"  {c}")

    lines.append("\n--- Potential target columns for SageMaker Autopilot ---")
    candidates = {
        "nazca_stake_pct":       "Predict ownership % Nazca will get (regression)",
        "valuation_cap_usd":     "Predict round valuation (regression)",
        "amount_raised_usd":     "Predict amount raised (regression)",
        "gross_margin":          "Predict gross margin % (regression)",
        "revenue_qoq_growth":    "Predict quarterly revenue growth (regression)",
        "nrr":                   "Predict net revenue retention (regression)",
        "burn_multiple":         "Predict burn efficiency (regression)",
    }
    for col, desc in candidates.items():
        present = "PRESENT" if col in df.columns and df[col].notna().any() else "missing"
        lines.append(f"  {col:<30} [{present}]  {desc}")

    lines.append("\n--- NOTE ---")
    lines.append(
        "SageMaker Autopilot needs at least ~100 rows and a clearly defined target column.\n"
        "With the current dataset size, start with a regression target that has the most non-null values.\n"
        "Remove the target column from features before uploading (Autopilot does this automatically\n"
        "if you specify the target column name in the job config)."
    )

    report_text = "\n".join(lines)
    print("\n" + report_text)
    info_path.write_text(report_text, encoding="utf-8")
    print(f"\nInfo written to: {info_path}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 60)
    print("Nazca → SageMaker CSV Preparation")
    print("=" * 60)

    sources = load_all_sources()
    df = merge_sources(sources)

    # Drop the internal source tracking column before saving
    df_out = df.drop(columns=["_source"], errors="ignore")

    df_out.to_csv(OUT_CSV, index=False)
    print(f"\nDataset saved: {OUT_CSV}  ({len(df_out)} rows × {len(df_out.columns)} cols)")

    report(df, OUT_INFO)

    print("\nNext steps:")
    print("  1. Review sagemaker_dataset_info.txt to pick your target column")
    print("  2. Upload sagemaker_dataset.csv to an S3 bucket")
    print("  3. Create a SageMaker Autopilot job pointing at that S3 path")
    print("     and specify the target column name")


if __name__ == "__main__":
    main()
