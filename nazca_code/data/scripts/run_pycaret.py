"""
run_ml.py  (uses scikit-learn instead of PyCaret)
--------------------------------------------------
Tests whether the available KPIs have any predictive signal for valuation.
Tries several models and reports how well each one does.

Usage:
    python run_pycaret.py

Output: prints results + saves ../output/ml_results.txt
"""

from pathlib import Path
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
from sklearn.linear_model import Ridge, Lasso
from sklearn.tree import DecisionTreeRegressor
from sklearn.model_selection import cross_val_score
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer

HERE   = Path(__file__).parent
OUTPUT = HERE.parent / "output"

FUND_REPORT_CSV      = OUTPUT / "fund_report_data.csv"
FALLBACK_CSV         = OUTPUT / "sagemaker_clean.csv"
RESULTS_FILE         = OUTPUT / "ml_results.txt"
TARGET               = "pre_money_value"
FALLBACK_TARGET      = "valuation_cap_usd"
MIN_ROWS             = 20

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

df, target_col = None, None

if FUND_REPORT_CSV.exists():
    candidate = pd.read_csv(FUND_REPORT_CSV)
    if TARGET in candidate.columns and candidate[TARGET].notna().sum() >= MIN_ROWS:
        df = candidate
        target_col = TARGET
        print(f"Using fund report data: {len(df)} rows")

if df is None:
    df = pd.read_csv(FALLBACK_CSV)
    target_col = FALLBACK_TARGET
    print(f"Using memo/Excel data: {len(df)} rows")

# Drop non-numeric identifier columns
drop_cols = ["company", "source_file", "investment_date", "currency",
             "industry", "region", "status", "quarter", "fund",
             "stage", "round", "memo_date"]
df = df.drop(columns=[c for c in drop_cols if c in df.columns])

# Drop rows with no target value
df = df[df[target_col].notna()].reset_index(drop=True)

# Drop columns that are more than 60% empty
fill_rates = df.notna().mean()
keep = fill_rates[fill_rates >= 0.4].index.tolist()
if target_col not in keep:
    keep.append(target_col)
df = df[keep]

features = [c for c in df.columns if c != target_col]
X = df[features]
y = df[target_col]

print(f"\nShape: {df.shape}")
print(f"Target: '{target_col}'  (min={y.min():.0f}  max={y.max():.0f}  mean={y.mean():.0f})")
print(f"Features ({len(features)}): {features}")
print(f"Rows with full data: {df[features + [target_col]].dropna().shape[0]}")

# ---------------------------------------------------------------------------
# Models to try
# ---------------------------------------------------------------------------

models = {
    "Ridge Regression":        make_pipeline(SimpleImputer(), StandardScaler(), Ridge()),
    "Lasso Regression":        make_pipeline(SimpleImputer(), StandardScaler(), Lasso()),
    "Decision Tree":           make_pipeline(SimpleImputer(), DecisionTreeRegressor(max_depth=4, random_state=42)),
    "Random Forest":           make_pipeline(SimpleImputer(), RandomForestRegressor(n_estimators=100, random_state=42)),
    "Gradient Boosting":       make_pipeline(SimpleImputer(), GradientBoostingRegressor(n_estimators=100, random_state=42)),
}

# ---------------------------------------------------------------------------
# Cross-validated scoring
# Use 5-fold CV; with small datasets fall back to leave-one-out (n_splits = n)
# ---------------------------------------------------------------------------

n_splits = min(5, len(df))
print(f"\nRunning {n_splits}-fold cross-validation on {len(df)} rows...\n")

results = []
for name, model in models.items():
    r2_scores   = cross_val_score(model, X, y, cv=n_splits, scoring="r2")
    mae_scores  = cross_val_score(model, X, y, cv=n_splits, scoring="neg_mean_absolute_error")
    r2_mean     = r2_scores.mean()
    mae_mean    = -mae_scores.mean()
    results.append({"Model": name, "R2 (avg)": round(r2_mean, 3), "MAE (avg)": round(mae_mean, 0)})
    print(f"  {name:<25}  R2={r2_mean:+.3f}   MAE={mae_mean:,.0f}")

results_df = pd.DataFrame(results).sort_values("R2 (avg)", ascending=False)

print("\n=== Ranked Results ===")
print(results_df.to_string(index=False))

# ---------------------------------------------------------------------------
# Feature importance from best tree-based model
# ---------------------------------------------------------------------------

print("\n=== Feature Importance (Random Forest) ===")
rf = make_pipeline(SimpleImputer(), RandomForestRegressor(n_estimators=100, random_state=42))
rf.fit(X, y)
importances = rf.named_steps["randomforestregressor"].feature_importances_
imp_df = pd.DataFrame({"feature": features, "importance": importances})
imp_df = imp_df.sort_values("importance", ascending=False)
for _, row in imp_df.iterrows():
    bar = "#" * int(row["importance"] * 50)
    print(f"  {row['feature']:<30} {row['importance']:.3f}  {bar}")

# ---------------------------------------------------------------------------
# Explain the scores
# ---------------------------------------------------------------------------

best_r2 = results_df.iloc[0]["R2 (avg)"]
print("\n=== What does this mean? ===")
if best_r2 > 0.7:
    verdict = "Strong signal — the model explains most of the variance in valuation."
elif best_r2 > 0.4:
    verdict = "Moderate signal — the model has some predictive power but misses a lot."
elif best_r2 > 0.1:
    verdict = "Weak signal — there's a hint of a pattern but data is too sparse to rely on."
else:
    verdict = "No signal — the model can't predict valuation from these features with this data size."
print(f"  Best R2: {best_r2:+.3f} → {verdict}")
print(f"  R2 guide: 1.0 = perfect | 0.0 = no better than guessing the mean | negative = worse than guessing")

# Save
output_text = results_df.to_string(index=False) + "\n\n" + imp_df.to_string(index=False)
output_text += f"\n\nBest R2: {best_r2:+.3f} → {verdict}"
RESULTS_FILE.write_text(output_text, encoding="utf-8")
print(f"\nSaved: {RESULTS_FILE}")
