"""Retrieve quarterly + annual financial statements via edgar (edgartools).

Outputs:
- `sec_financial_statements_quarterly.csv` / `.xlsx`
- `sec_financial_statements_annual.csv` / `.xlsx`
- `sec_financial_statements_monthly_example.csv` / `.xlsx` (derived example month)
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from edgar import Company, set_identity


set_identity("dan@nazca.vc")

TICKERS = [
    # initial tech
    "AAPL",
    "TSLA",
    "GOOG",
    "GOOGL",
    "META",
    "NVDA",
    # semis / related
    "TSM",
    "AVGO",
    "AMD",
    "MRVL",
    "ASML",
    "SMCI",
    # cybersecurity
    "CRWD",
    "PANW",
    "FTNT",
    "ZS",
    "OKTA",
    "NET",
    # ETFs (may not have SEC operating company statements)
    "SOXX",
    "CIBR",
    "HACK",
]

MONTHS_BACK = 36


@dataclass(frozen=True)
class StatementSpec:
    name: str
    getter: str


STATEMENTS = [
    StatementSpec(name="balance_sheet", getter="balance_sheet"),
    StatementSpec(name="income_statement", getter="income_statement"),
    StatementSpec(name="cash_flow", getter="cashflow_statement"),
]


def _normalize_period_columns(df: pd.DataFrame) -> list[pd.Timestamp]:
    date_cols: list[pd.Timestamp] = []
    for col in df.columns:
        if isinstance(col, pd.Timestamp):
            date_cols.append(col.normalize())
        elif isinstance(col, str) and len(col) == 10 and col[4] == "-" and col[7] == "-":
            try:
                date_cols.append(pd.to_datetime(col).normalize())
            except Exception:
                pass
    return sorted(set(date_cols))


def _statement_to_long(
    ticker: str,
    statement_name: str,
    statement_df: pd.DataFrame,
    date_cols: list[pd.Timestamp],
    freq: str,
) -> pd.DataFrame:
    rows = []
    for _, r in statement_df.iterrows():
        concept = r.get("concept")
        label = r.get("label")
        unit = r.get("unit")
        for d in date_cols:
            # Columns may be strings like '2025-09-27' or timestamps.
            col_key = d.strftime("%Y-%m-%d")
            v = r.get(col_key)
            if pd.isna(v):
                continue
            try:
                value = float(str(v).replace(",", "").replace("$", "").strip())
            except Exception:
                continue
            rows.append(
                {
                    "ticker": ticker,
                    "statement": statement_name,
                    "freq": freq,
                    "period_end": d,
                    "year": int(d.year),
                    "quarter": int(d.quarter),
                    "concept": None if pd.isna(concept) else str(concept),
                    "label": None if pd.isna(label) else str(label),
                    "unit": None if pd.isna(unit) else str(unit),
                    "value": value,
                }
            )
    return pd.DataFrame(rows)


def extract_statements(ticker: str, months_back: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    company = Company(ticker)
    financials = company.get_financials()
    if financials is None:
        return pd.DataFrame(), pd.DataFrame()

    quarterly_parts: list[pd.DataFrame] = []
    annual_parts: list[pd.DataFrame] = []

    cutoff = (pd.Timestamp.today(tz="UTC").normalize() - pd.DateOffset(months=months_back)).tz_localize(None)

    for spec in STATEMENTS:
        getter = getattr(financials, spec.getter)
        stmt = getter() if callable(getter) else getter
        if stmt is None:
            continue

        df = stmt.to_dataframe()
        date_cols = _normalize_period_columns(df)
        date_cols = [d for d in date_cols if d >= cutoff]
        if not date_cols:
            continue

        # Period ends vary by issuer fiscal calendar; detect quarterly vs annual by count per year.
        by_year: dict[int, list[pd.Timestamp]] = {}
        for d in date_cols:
            by_year.setdefault(int(d.year), []).append(d)
        q_cols: list[pd.Timestamp] = []
        a_cols: list[pd.Timestamp] = []
        for y, ds in by_year.items():
            ds_sorted = sorted(ds)
            if len(ds_sorted) >= 3:
                q_cols.extend(ds_sorted)
            else:
                # If only one period in a year, treat it as annual
                a_cols.extend(ds_sorted)

        q_cols = sorted(set(q_cols))
        a_cols = sorted(set(a_cols))

        if q_cols:
            quarterly_parts.append(_statement_to_long(ticker, spec.name, df, q_cols, freq="quarterly"))
        if a_cols:
            annual_parts.append(_statement_to_long(ticker, spec.name, df, a_cols, freq="annual"))

    q_df = pd.concat(quarterly_parts, ignore_index=True) if quarterly_parts else pd.DataFrame()
    a_df = pd.concat(annual_parts, ignore_index=True) if annual_parts else pd.DataFrame()
    return q_df, a_df


def extract_quarterly_from_10q(ticker: str, months_back: int) -> pd.DataFrame:
    """Extract quarterly facts by iterating 10-Q filings and pulling values from each filing's XBRL."""
    try:
        company = Company(ticker)
    except Exception:
        return pd.DataFrame()
    cutoff = (pd.Timestamp.today(tz="UTC").normalize() - pd.DateOffset(months=months_back)).tz_localize(None)

    filings = company.get_filings(form="10-Q")
    if len(filings) == 0:
        return pd.DataFrame()

    desired = {
        "us-gaap:Assets": ("balance_sheet", "Assets"),
        "us-gaap:Liabilities": ("balance_sheet", "Liabilities"),
        "us-gaap:StockholdersEquity": ("balance_sheet", "StockholdersEquity"),
        "us-gaap:CashAndCashEquivalentsAtCarryingValue": ("balance_sheet", "CashAndCashEquivalents"),
        "us-gaap:Revenues": ("income_statement", "Revenues"),
        "us-gaap:NetIncomeLoss": ("income_statement", "NetIncomeLoss"),
        "us-gaap:NetCashProvidedByUsedInOperatingActivities": ("cash_flow", "NetCashFromOperations"),
    }

    rows = []
    # Avoid direct slicing/indexing of Filings due to known pyarrow ChunkedArray issues.
    try:
        filings_df = filings.head(16).to_pandas()
    except Exception:
        return pd.DataFrame()

    if filings_df is None or len(filings_df) == 0:
        return pd.DataFrame()

    # cap to a reasonable number; 36 months is typically <= 12 10-Qs
    for _, filing_row in filings_df.iterrows():
        try:
            accession_number = filing_row.get("accession_number")
            filing_date = filing_row.get("filing_date")
            if pd.isna(accession_number):
                continue

            filing = company.get_filings(accession_number=str(accession_number))
            # get_filings(accession_number=...) returns a Filings collection; take first row safely
            filing_one = filing.head(1)
            filing_one_df = filing_one.to_pandas()
            if len(filing_one_df) == 0:
                continue
            filing_obj = filing_one[0].obj()  # single index should be safe for size=1

            obj = filing_obj
            period_end = obj.period_of_report
            if period_end is None:
                continue
            period_end = pd.to_datetime(period_end).tz_localize(None).normalize()
            if period_end < cutoff:
                continue

            fin = getattr(obj, "financials", None)
            if fin is None:
                continue

            # Use statement tables from the 10-Q itself.
            for spec in STATEMENTS:
                getter = getattr(fin, spec.getter)
                stmt = getter() if callable(getter) else getter
                if stmt is None:
                    continue
                stmt_df = stmt.to_dataframe()
                date_cols = _normalize_period_columns(stmt_df)
                # Choose the column closest to the report period
                if not date_cols:
                    continue
                closest = min(date_cols, key=lambda d: abs((d - period_end).days))
                long_df = _statement_to_long(
                    ticker=ticker,
                    statement_name=spec.name,
                    statement_df=stmt_df,
                    date_cols=[closest],
                    freq="quarterly",
                )
                if long_df.empty:
                    continue
                long_df["source"] = "10-Q financials"
                long_df["filing_date"] = filing_date
                long_df["accession_number"] = str(accession_number)
                rows.append(long_df)
        except Exception:
            continue

    if not rows:
        return pd.DataFrame()

    df = pd.concat([r for r in rows if isinstance(r, pd.DataFrame)], ignore_index=True)
    if df.empty:
        return df
    return df.sort_values(["ticker", "statement", "period_end", "concept"], na_position="last")


def build_monthly_example(quarterly_df: pd.DataFrame) -> pd.DataFrame:
    if quarterly_df.empty:
        return quarterly_df

    # Derived example month: take one quarter-end point and shift to mid-quarter month end.
    # This is NOT an SEC-reported monthly statement; it's a labeled example derived from quarterly periods.
    example = quarterly_df.copy()
    example["derived"] = True
    example["derived_note"] = "Derived example month: period_end shifted from quarter-end; values unchanged (illustration only)."
    example["period_end"] = pd.to_datetime(example["period_end"]) - pd.offsets.MonthEnd(1)
    example["freq"] = "monthly_example"
    return example

def main():
    print("=" * 70)
    print("SEC Financial Statements Extraction (Quarterly + Annual + Monthly Example)")
    print("=" * 70)

    all_q: list[pd.DataFrame] = []
    all_a: list[pd.DataFrame] = []

    for t in TICKERS:
        print(f"\n--- {t} ---")
        try:
            q_df, a_df = extract_statements(t, months_back=MONTHS_BACK)
        except Exception as e:
            print(f"  Skipping {t} due to error: {e}")
            q_df, a_df = pd.DataFrame(), pd.DataFrame()

        # Prefer quarterly from 10-Q filings (more reliable for quarterly cadence)
        q10 = extract_quarterly_from_10q(t, months_back=MONTHS_BACK)
        if not q10.empty:
            all_q.append(q10)
            print(f"  Quarterly rows (10-Q XBRL): {len(q10)}")
        elif not q_df.empty:
            all_q.append(q_df)
            print(f"  Quarterly rows (financials fallback): {len(q_df)}")
        else:
            print("  Quarterly rows: 0")
        if not a_df.empty:
            all_a.append(a_df)
            print(f"  Annual rows: {len(a_df)}")
        else:
            print("  Annual rows: 0")

    quarterly = pd.concat(all_q, ignore_index=True) if all_q else pd.DataFrame()
    annual = pd.concat(all_a, ignore_index=True) if all_a else pd.DataFrame()
    monthly_example = build_monthly_example(quarterly)

    if not quarterly.empty:
        quarterly = quarterly.sort_values(["ticker", "statement", "period_end", "concept"], na_position="last")
    if not annual.empty:
        annual = annual.sort_values(["ticker", "statement", "period_end", "concept"], na_position="last")

    quarterly.to_csv("sec_financial_statements_quarterly.csv", index=False)
    annual.to_csv("sec_financial_statements_annual.csv", index=False)
    monthly_example.to_csv("sec_financial_statements_monthly_example.csv", index=False)

    quarterly.to_excel("sec_financial_statements_quarterly.xlsx", index=False, engine="openpyxl")
    annual.to_excel("sec_financial_statements_annual.xlsx", index=False, engine="openpyxl")
    monthly_example.to_excel("sec_financial_statements_monthly_example.xlsx", index=False, engine="openpyxl")

    print("\nSaved:")
    print("  - sec_financial_statements_quarterly.(csv|xlsx)")
    print("  - sec_financial_statements_annual.(csv|xlsx)")
    print("  - sec_financial_statements_monthly_example.(csv|xlsx)")

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
