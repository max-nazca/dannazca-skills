import re 
import pdfplumber
import pandas as pd
from pathlib import Path

# re — Python's regex library, for pattern matching text
# pdfplumber — reads PDFs and gives you the text as a string
# pandas — for building and saving the CSV
# pathlib.Path — cleaner way to work with file paths than strings

HERE   = Path(__file__).parent # folder this script lives in (scripts/)
SOURCE = HERE.parent / "source" # one level up, into data/source/
OUTPUT = HERE.parent / "output" # where we save the csv

# explicit list of the two folders that actually contain memos, nothing else
MEMO_FOLDERS = [
    SOURCE / "1_ Investment Memos",
    SOURCE / "1_NAZCA_I" / "3_Investment_Memos_&_Decks" / "1_Investment_Memos",
    SOURCE / "4_ Investment Memos & Decks" / "1_ Investment Memos",
]

# reads a PDF and returns its text as one string
def read_pdf(path: Path) -> str:
    text = ""
    with pdfplumber.open(path) as pdf:
        # loops through all pages
        for page in pdf.pages:
            page_text = page.extract_text()
            # if they are blank or images, skip them
            if page_text:
                text += page_text + "\n"
    return text

# extracts one value from the text using regex
def find(pattern: str, text: str) -> str | None:
    # scans whole text looking for the pattern
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None

def to_number(text: str) -> float | None:
    if not text:
        return None
    text = text.lower().replace(",", "")
    match = re.search(r"([\d.]+)\s*(m|mm|million|b|bn|billion|k|thousand)?", text)
    if not match:
        return None
    # group(1) is what's inside the 1st parentheses
    number = float(match.group(1))
    # group(2) is what's inside the second paranetheses, the suffix
    suffix = match.group(2)
    multipliers = {
        "k": 1_000, "thousand": 1_000,
        "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000,
        "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
    }
    return number * multipliers.get(suffix, 1)

# extracts all KPIs from one memo's text
def extract_kpis(text: str, company: str, source_file: str) -> dict:
    row = {
        "company": company,
        "source_file": source_file,
    }

    # --- Investment Terms ---
    # match both "$25M pre-money valuation" and "pre-money valuation of $25M"
    row["pre_money_valuation"] = to_number(find(
        r"(?:pre[- ]money\s+valuation\s+of\s+(?:USD?|US)?\s*\$?|(?:USD?|US)?\s*\$?)([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)\s+pre[- ]money\s+valuation", text) or find(
        r"pre[- ]money\s+valuation\s+of\s+(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)", text))

    # match both "$35M post-money valuation cap" and "post-money valuation cap of $35M"
    row["post_money_valuation"] = to_number(find(
        r"(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)\s+post[- ]money\s+valuation", text) or find(
        r"post[- ]money\s+valuation\s+(?:cap\s+)?of\s+(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)", text))

    row["round_size"] = to_number(find(
        r"[Rr]aising\s+(?:a\s+)?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)", text))

    row["nazca_investment"] = to_number(find(
        r"[Nn]azca\s+(?:will\s+)?(?:participate|invest|lead)[^\n]*?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)\s+investment", text))

    row["nazca_stake_pct"] = find(
        r"[Nn]azca\s+(?:would\s+)?own\s+a?\s*~?([\d.]+)\s*%\s+stake", text)

    row["stage"] = find(
        r"\b(pre[- ]seed|seed\s+extension|seed|series\s+[a-dA-D]|bridge|safe)\b", text)

    row["irr_pct"] = find(
        r"\bIRR\s+(?:of\s+)?~?([\d.]+)\s*%", text)

    row["cash_on_cash_multiple"] = find(
        r"([\d.]+)x\s+cash[- ]on[- ]cash\s+multiple", text)

    row["rof"] = find(
        r"\bROF\s+(?:of\s+)?~?([\d.]+)x", text)

    # --- Traction ---
    # broader ARR pattern: "ARR of $450K", "ARR of approximately $3M", "$450K in ARR"
    row["arr"] = to_number(find(
        r"(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)\s+in\s+ARR", text) or find(
        r"\bARR\s+(?:of\s+)?(?:approximately\s+)?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    row["mrr"] = to_number(find(
        r"\bMRR\s+(?:of\s+)?(?:approximately\s+)?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    # broader GMV: "monthly GMV", "installed GMV", "signed GMV", "GMV of"
    row["gmv"] = to_number(find(
        r"(?:monthly|installed|signed|annual)?\s*GMV\s+(?:of\s+|grew\s+)?~?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    row["revenue"] = to_number(find(
        r"revenues?\s+(?:of\s+)?~?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    row["gross_margin_pct"] = find(
        r"([\d.]+)\s*%\s+gross\s+(?:profit\s+)?margin", text)

    row["growth_rate_pct"] = find(
        r"(?:growing|growth|grew)\s+(?:at\s+)?~?([\d.]+)\s*%\s+(?:MoM|YoY|month)", text)

    row["ebitda_positive"] = (
        "1" if re.search(r"EBITDA\s+positive", text, re.IGNORECASE) else "0"
    )

    # --- Unit Economics ---
    row["ltv"] = to_number(find(
        r"\bLTV\s+(?:of\s+)?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    row["cac"] = to_number(find(
        r"\bCAC\s+(?:of\s+)?(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion|k|thousand)?)", text))

    row["ltv_cac_ratio"] = find(
        r"([\d.]+)x\s+LTV[/\-]CAC", text)

    # handle both digits ("3 months") and words ("three months")
    WORD_NUMS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
                 "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
                 "twelve": "12", "eighteen": "18", "twenty": "20", "twenty-four": "24"}
    payback_raw = find(
        r"(?:repaid|payback|paid\s+back)\s+(?:within\s+)?([\w-]+)\s+month", text)
    if payback_raw:
        row["cac_payback_months"] = WORD_NUMS.get(payback_raw.lower(), payback_raw)
    else:
        row["cac_payback_months"] = None

    # --- Team & Market ---
    row["headcount"] = find(
        r"(?:\+)?([\d,]+)\s+(?:FTEs?|employees|team\s+members?)\b", text)

    row["tam"] = to_number(find(
        r"(?:total\s+addressable\s+market|TAM|market\s+(?:size|opportunity))[^\d$]*(?:USD?|US)?\s*\$?([\d.,]+\s*(?:m|mm|million|b|bn|billion)?)", text))

    return row

def main():
    rows = []
    # every memo adds one dictionary to this list

    # loop through the 3 memo folders
    for folder in MEMO_FOLDERS:
        if not folder.exists():
            print(f"  WARNING: folder not found: {folder}")
            continue

        # rglob is recursive so we search subfolders
        # sorted is putting them in alphabetical order
        pdfs = sorted(folder.rglob("*.pdf"))
        print(f"\n{folder.name}: {len(pdfs)} PDFs")

        for pdf_path in pdfs:
            company = pdf_path.parent.name
            print(f"  {company} / {pdf_path.name}")
            text = read_pdf(pdf_path)
            row = extract_kpis(text, company, pdf_path.name)
            rows.append(row)

    if not rows:
        print("No data extracted.")
        return

    OUTPUT.mkdir(exist_ok=True)
    df = pd.DataFrame(rows)
    out_path = OUTPUT / "memo_extracted.csv"
    # index is false so don't add a row number column
    df.to_csv(out_path, index=False)

    print(f"\nExtracted {len(df)} rows x {len(df.columns)} columns")
    print(f"Saved: {out_path}")

    print("\nFill rates:")
    for col in df.columns:
        filled = df[col].notna().sum()
        pct = filled / len(df) * 100
        print(f"  {col:<25} {filled:>3}/{len(df)}  ({pct:.0f}%)")


if __name__ == "__main__":
    main()
