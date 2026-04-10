"""
fund_report_extractor.py
------------------------
Extracts per-company financial data from Nazca quarterly fund reports.

Each report contains a "FINANCIAL REPORT" page per company with:
  - Company name, industry, region, stage
  - Ownership %, invested capital, pre-money value
  - Revenue, COGS, EBITDA, net income, cash (quarterly)
  - Headcount (where available)

One row per company per quarter in the output.

Usage:
    python fund_report_extractor.py

Reads:   ../source/fund_reports/*.pdf
Outputs: ../output/fund_report_data.csv
         ../output/fund_report_audit.txt
"""

from __future__ import annotations
import re
from pathlib import Path
import pandas as pd
import pdfplumber

HERE         = Path(__file__).parent
FUND_REPORTS = HERE.parent / "source" / "1_ NAZCA I" / "1_ Fund Reports"
OUTPUT       = HERE.parent / "output"
OUT_CSV      = OUTPUT / "fund_report_data.csv"
OUT_AUDIT    = OUTPUT / "fund_report_audit.txt"


# ---------------------------------------------------------------------------
# Parse quarter + year from filename
# e.g. "Nazca MX - Portfolio Report - Q1-2015.pdf" → ("Q1", 2015)
# ---------------------------------------------------------------------------

def parse_quarter_year(filename: str) -> tuple[str, int] | tuple[None, None]:
    m = re.search(r"(Q[1-4])[\s\-]+(\d{4})", filename, re.IGNORECASE)
    if m:
        return m.group(1).upper(), int(m.group(2))
    return None, None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_float(text: str) -> float | None:
    """Parse a currency / number string to float."""
    if not text:
        return None
    t = re.sub(r"[^\d.\-]", "", str(text).replace(",", ""))
    # Handle parentheses as negative: ($123) → -123
    if "(" in str(text) and ")" in str(text):
        t = "-" + t
    try:
        return float(t) if t not in ("", "-", ".") else None
    except ValueError:
        return None


def _find(pattern: str, text: str, group: int = 1) -> str | None:
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(group).strip() if m else None


# ---------------------------------------------------------------------------
# Extract one FINANCIAL REPORT page
# ---------------------------------------------------------------------------

def extract_financial_page(text: str, quarter: str, year: int, source_file: str) -> dict:
    """Parse a single FINANCIAL REPORT page and return a data row."""
    row: dict = {
        "quarter": quarter,
        "year": year,
        "source_file": source_file,
    }

    # --- Company name: line immediately after "FINANCIAL REPORT" header ---
    m = re.search(r"FINANCIAL REPORT\s*\n+([^\n]+)", text)
    if m:
        row["company"] = m.group(1).strip()

    # --- Company overview fields ---
    row["investment_date"]  = _find(r"Investment Date\s+([\w\-]+)", text)
    row["industry"]         = _find(r"Industry\s+([^\n]+?)(?:\s{2,}|\n)", text)
    row["region"]           = _find(r"Region\s+([^\n]+?)(?:\s{2,}|\n)", text)
    row["status"]           = _find(r"Status\s+(Operational|Pre-Operational|Product Development|Startup|[^\n]+?)(?:\s{2,}|\n)", text)
    row["currency"]         = _find(r"Currency\s+(\w+)", text)

    # Ownership %
    pct = _find(r"Ownership\s*%\s*([\d.]+)\s*%", text)
    row["ownership_pct"] = float(pct) if pct else None

    # Capital figures
    for label, key in [
        ("Invested Capital", "invested_capital"),
        ("Committed Capital", "committed_capital"),
        ("Pre-Money Value", "pre_money_value"),
    ]:
        val = _find(rf"{label}\s+\$?([\d,]+(?:\.\d+)?)", text)
        row[key] = _to_float(val)

    # --- Financial Summary: grab the most recent period column values ---
    # The table has columns: ACQ | Q_prior | Month1 | Month2 | Month3 | Q_current | ...
    # We want the quarterly (Q_current) column — last numeric group on each row.
    fin_section = ""
    m = re.search(r"Financial Summary(.+?)(?:Financial Ratios|Financial Trends|$)", text, re.DOTALL)
    if m:
        fin_section = m.group(1)

    for metric, key in [
        ("Revenue",    "revenue"),
        ("COGS",       "cogs"),
        (r"SG&A",      "sga"),
        ("EBITDA",     "ebitda"),
        ("Net Income", "net_income"),
        ("Cash",       "cash"),
    ]:
        # Find the line, extract all dollar amounts, take the quarterly column (index 5 if present, else last)
        line_m = re.search(rf"^{metric}[^\n]*", fin_section, re.IGNORECASE | re.MULTILINE)
        if line_m:
            amounts = re.findall(r"\(?\$?[\d,]+(?:\.\d+)?\)?", line_m.group(0))
            amounts = [_to_float(a) for a in amounts if _to_float(a) is not None]
            if amounts:
                # Index 5 = quarterly column (ACQ, Q_prior, M1, M2, M3, Q_current); fall back to last
                row[key] = amounts[5] if len(amounts) > 5 else amounts[-1]

    # --- Headcount from KPIs table ---
    hc = _find(r"Headcount\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+([\d.]+)", text)
    if not hc:
        hc = _find(r"Headcount[\s\-]+([\d]+)", text)
    row["headcount"] = int(float(hc)) if hc else None

    return row


# ---------------------------------------------------------------------------
# Process one PDF
# ---------------------------------------------------------------------------

def process_report(pdf_path: Path) -> list[dict]:
    quarter, year = parse_quarter_year(pdf_path.name)
    if not quarter:
        print(f"  WARNING: could not parse quarter/year from '{pdf_path.name}' — skipping")
        return []

    rows = []
    current_fin_text = ""
    in_fin_page = False

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""

            if "FINANCIAL REPORT" in text:
                # Save previous if any
                if in_fin_page and current_fin_text:
                    row = extract_financial_page(current_fin_text, quarter, year, pdf_path.name)
                    if row.get("company"):
                        rows.append(row)
                current_fin_text = text
                in_fin_page = True
            elif in_fin_page:
                # Some financial reports spill onto the next page
                if any(kw in text for kw in ["Financial Ratios", "OPERATIONAL REPORT", "Snapshot", "General"]):
                    row = extract_financial_page(current_fin_text, quarter, year, pdf_path.name)
                    if row.get("company"):
                        rows.append(row)
                    current_fin_text = ""
                    in_fin_page = False
                else:
                    current_fin_text += "\n" + text

        # Catch last page
        if in_fin_page and current_fin_text:
            row = extract_financial_page(current_fin_text, quarter, year, pdf_path.name)
            if row.get("company"):
                rows.append(row)

    return rows


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    pdfs = sorted(FUND_REPORTS.rglob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in {FUND_REPORTS}")
        return

    print(f"Found {len(pdfs)} fund report PDF(s)")

    all_rows = []
    audit_lines = []

    for pdf in pdfs:
        print(f"\nProcessing: {pdf.name}")
        rows = process_report(pdf)
        print(f"  Extracted {len(rows)} company records")
        for r in rows:
            company = r.get("company", "?")
            rev = r.get("revenue")
            nav = r.get("pre_money_value")
            own = r.get("ownership_pct")
            print(f"    {company:<30} revenue={rev}  pre_money={nav}  ownership={own}%")
            audit_lines.append(f"{pdf.name} | {r.get('quarter')} {r.get('year')} | {company}")
        all_rows.extend(rows)

    if not all_rows:
        print("\nNo data extracted. Check that PDFs follow the expected format.")
        return

    df = pd.DataFrame(all_rows)

    # Reorder columns sensibly
    id_cols = ["company", "quarter", "year", "industry", "region", "status", "currency", "source_file"]
    fin_cols = ["ownership_pct", "invested_capital", "committed_capital", "pre_money_value",
                "revenue", "cogs", "sga", "ebitda", "net_income", "cash", "headcount", "investment_date"]
    col_order = [c for c in id_cols + fin_cols if c in df.columns]
    df = df[col_order]

    OUTPUT.mkdir(exist_ok=True)
    df.to_csv(OUT_CSV, index=False)
    OUT_AUDIT.write_text("\n".join(audit_lines), encoding="utf-8")

    print(f"\n=== Summary ===")
    print(f"Total rows: {len(df)}  |  Companies: {df['company'].nunique() if 'company' in df.columns else '?'}")
    print(f"Quarters covered: {sorted(df[['year','quarter']].drop_duplicates().apply(lambda r: f\"{r['quarter']} {r['year']}\", axis=1).tolist())}")
    print(f"\nFill rates:")
    for col in [c for c in col_order if c not in id_cols]:
        filled = df[col].notna().sum()
        print(f"  {col:<25} {filled:>4}/{len(df)}  ({filled/len(df)*100:.0f}%)")
    print(f"\nSaved: {OUT_CSV}")
    print(f"Saved: {OUT_AUDIT}")


if __name__ == "__main__":
    main()
