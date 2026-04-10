"""
peek_memos.py
-------------
Prints the first 1000 characters of a sample of investment memos
so we can see what KPIs are actually in the text before writing extractors.
"""

import pdfplumber
from pathlib import Path

HERE    = Path(__file__).parent
DATA    = HERE.parent.parent
SOURCE  = DATA / "source"
SCRATCH = DATA / "scratch"

MEMO_FOLDERS = [
    SOURCE / "1_ Investment Memos",
    SOURCE / "1_ NAZCA I" / "3_ Investment Memos & Decks" / "1_ Investment Memos",
    SOURCE / "4_ Investment Memos & Decks" / "1_ Investment Memos",
]

# Collect all PDFs
all_pdfs = []
for folder in MEMO_FOLDERS:
    all_pdfs.extend(sorted(folder.rglob("*.pdf")))

# Sample every other one (roughly half)
sample = all_pdfs[::2]

print(f"Total memos found: {len(all_pdfs)}")
print(f"Sampling: {len(sample)}")

SCRATCH.mkdir(exist_ok=True)
out_file = SCRATCH / "memo_peek.txt"

with open(out_file, "w", encoding="utf-8") as out:
    for pdf_path in sample:
        header = f"{'=' * 60}\nFILE: {pdf_path.name}\nFOLDER: {pdf_path.parent.name}\n{'=' * 60}\n"
        out.write(header)

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    out.write(page_text + "\n")

        out.write("\n")

print(f"Saved: {out_file}")