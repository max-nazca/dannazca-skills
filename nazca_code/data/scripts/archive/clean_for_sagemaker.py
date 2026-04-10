"""
clean_for_sagemaker.py
----------------------
Drops rows missing the target column and drops columns that are too sparse
to be useful, then saves a clean CSV ready for SageMaker Canvas.

Usage:
    python clean_for_sagemaker.py

Output: ../output/sagemaker_clean.csv
"""

from pathlib import Path
import pandas as pd

HERE      = Path(__file__).parent
INPUT     = HERE.parent / "output" / "sagemaker_dataset.csv"
OUTPUT    = HERE.parent / "output" / "sagemaker_clean.csv"

TARGET_COL       = "valuation_cap_usd"
MIN_FILL_RATE    = 0.30   # drop columns with less than 30% of rows filled
DROP_COLS        = ["_source", "memo_date"]   # not useful as ML features

df = pd.read_csv(INPUT)
print(f"Starting shape: {df.shape}")

# 1. Drop rows where target is missing (SageMaker requirement)
before = len(df)
df = df[df[TARGET_COL].notna()]
print(f"Dropped {before - len(df)} rows with no target value. Remaining: {len(df)}")

# 2. Drop columns that are mostly empty
col_fill = df.notna().mean()
sparse_cols = col_fill[col_fill < MIN_FILL_RATE].index.tolist()
sparse_cols = [c for c in sparse_cols if c != TARGET_COL]
df = df.drop(columns=sparse_cols, errors="ignore")
print(f"Dropped {len(sparse_cols)} sparse columns (<{MIN_FILL_RATE*100:.0f}% fill): {sparse_cols}")

# 3. Drop columns that aren't useful as features
df = df.drop(columns=DROP_COLS, errors="ignore")

# 4. Report what's left
print(f"\nFinal shape: {df.shape}")
print(f"Target column '{TARGET_COL}': {df[TARGET_COL].notna().sum()}/{len(df)} rows filled")
print(f"\nRemaining columns:")
for col in df.columns:
    filled = df[col].notna().sum()
    print(f"  {col:<40} {filled:>3}/{len(df)}  ({filled/len(df)*100:.0f}%)")

df.to_csv(OUTPUT, index=False)
print(f"\nSaved: {OUTPUT}")
print(f"Upload this file to SageMaker Canvas and set '{TARGET_COL}' as the target.")
