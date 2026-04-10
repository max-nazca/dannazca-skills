"""
peek_fund_reports.py
--------------------
Dumps the full text of a sample of fund report PDFs to scratch/fund_report_peek.txt
so we can see what data is available before writing the extractor.
"""

import pdfplumber
from pathlib import Path

HERE    = Path(__file__).parent
DATA    = HERE.parent.parent
SOURCE  = DATA / "source" / "1_ NAZCA I" / "1_ Fund Reports"
SCRATCH = DATA / "scratch"

# collect one report per year (first one alphabetically)
all_pdfs = []
for year_folder in sorted(SOURCE.iterdir()):
    if year_folder.is_dir():
        pdfs = sorted(year_folder.glob("*.pdf"))
        if pdfs:
            all_pdfs.append(pdfs[0])  # one per year

print(f"Sampling {len(all_pdfs)} reports (one per year)\n")

SCRATCH.mkdir(exist_ok=True)
out_file = SCRATCH / "fund_report_peek.txt"

with open(out_file, "w", encoding="utf-8") as out:
    for i, pdf_path in enumerate(all_pdfs, 1):
        print(f"[{i}/{len(all_pdfs)}] {pdf_path.name} ...")
        header = f"{'=' * 60}\nFILE: {pdf_path.name}\n{'=' * 60}\n"
        out.write(header)
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    out.write(page_text + "\n")
        print(f"       done")
        out.write("\n")

print(f"\nSaved: {out_file}")