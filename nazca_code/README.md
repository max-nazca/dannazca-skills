# Nazca Data Science Workflow

Data pipeline and ML experimentation tools for the Nazca Ventures LP platform.
Part of the NAZCA Agentic System (Phase S1 — Foundation).

## Role Context

This directory is maintained by the **ML Trainee** role.
Access scope: Lambda + SageMaker, compute + data tools, S3 reads.
No prod database writes, no workflow execution (FastAPI/n8n).
See `documentation/Nazca_Governance_Blueprint_v1.md` Section 1.3 for full RBAC details.

## Architecture (Where This Fits)

```
NAZCA Agentic System
├── FastAPI Bridge (RBAC + routing)        ← not our scope
├── LangChain Orchestration                ← not our scope
├── n8n Automation                         ← not our scope
├── SEC Edgar MCP (financial data)         ← we consume this data
├── PostgreSQL/Aurora (persistence)        ← read-only for us
├── S3 (artifact storage)                  ← we read artifacts
└── Data Science Workflows  ← THIS DIRECTORY
    ├── PDF extraction (memos + fund reports)
    ├── Feature engineering (GUR framework)
    ├── ML model training (scikit-learn)
    └── Output CSVs for SageMaker / analysis
```

## Directory Structure

```
nazca_code/
├── data/
│   ├── scripts/           # Pipeline scripts
│   │   └── explore/       # One-off exploration scripts (not part of pipeline)
│   ├── source/            # Raw input data (downloaded from S3: nazcadropbox)
│   │   ├── 1_ Investment Memos/       # 24 companies, Fund II memos
│   │   ├── 1_ NAZCA I/                # Fund I data
│   │   │   ├── 1_ Fund Reports/       # Quarterly reports 2015-2024
│   │   │   └── 3_ Investment Memos & Decks/
│   │   └── 4_ Investment Memos & Decks/  # Fund IV memos
│   ├── output/            # Pipeline outputs (CSVs used for ML)
│   ├── scratch/           # Exploratory outputs, peeks, logs
│   └── tidy/              # Tidy data transformation (supervisor skill)
├── original_scripts/      # LP agent, DB loader, WhatsApp handler
└── README.md              # This file
```

## Scripts

### Active Pipeline (scripts/)

| Script | Input | Output | Purpose |
|--------|-------|--------|---------|
| `memo_extractor.py` | `source/**/Investment Memos/*.pdf` | `output/memo_extracted.csv` | Extract 18 KPIs from investment memos (valuation, IRR, ARR, stake, LTV/CAC, etc.) |
| `fund_report_extractor.py` | `source/1_ NAZCA I/1_ Fund Reports/` | `output/fund_report_data.csv` | Extract quarterly financials from fund reports (revenue, EBITDA, cash, headcount) |
| `run_pycaret.py` | `output/fund_report_data.csv` | `output/ml_results.txt` | Cross-validated regression (Ridge, Lasso, RF, GBM, DT) |
| `run_pipeline.py` | — | — | Runs all pipeline steps in sequence |
| `s3_download.py` | S3 bucket: nazcadropbox | `source/` | Download new files from S3, keeping folder structure |

### NAZCA Platform Scripts (scripts/) — not our scope yet

| Script | Purpose |
| --- | --- |
| `retrieve_quarterly_financials.py` | Pulls SEC EDGAR data for Workflow 5B |
| `sec_gur_variable_normalization.py` | Maps SEC data to 45-variable GUR framework |

### Exploration Scripts (scripts/explore/)

| Script | Purpose |
|--------|---------|
| `peek_memos.py` | Dumps full text of sampled memos to `scratch/memo_peek.txt` |

### Archived Scripts (scripts/archive/)

Old scripts no longer in use. Kept for reference.

| Script | Reason archived |
| --- | --- |
| `prepare_sagemaker_csv.py` | Excel source files removed |
| `clean_for_sagemaker.py` | Will rewrite as part of merge step |
| `nazca3_followon_targeted_extractor.py` | Superseded by `memo_extractor.py` |
| `gur_create_complete_excel.py` | Depends on GUR normalization (not our scope yet) |

## Quick Start

```bash
conda activate nazca

# Download latest data from S3
python nazca_code/data/scripts/s3_download.py

# Extract KPIs from investment memos
python nazca_code/data/scripts/memo_extractor.py

# Extract financials from fund reports
python nazca_code/data/scripts/fund_report_extractor.py

# Run ML models
python nazca_code/data/scripts/run_pycaret.py
```

## Data Sources

All raw data lives in `source/`, downloaded from S3 bucket `nazcadropbox`:

| Folder | Content | Extractor |
|--------|---------|-----------|
| `1_ Investment Memos/` | 24 company folders, Fund II memos | `memo_extractor.py` |
| `1_ NAZCA I/3_ Investment Memos.../` | 12 Fund I memos | `memo_extractor.py` |
| `4_ Investment Memos & Decks/.../` | 21 Fund IV company folders | `memo_extractor.py` |
| `1_ NAZCA I/1_ Fund Reports/` | Quarterly reports 2015-2024 | `fund_report_extractor.py` |

## Next Steps

1. Tune regex patterns in `memo_extractor.py` based on fill rates
2. Write extractor for fund report data (quarterly financials)
3. Merge all extracted CSVs into one training dataset
4. Clean merged data and run ML models

## GUR Framework (45 Variables)

The core analytics model used for portfolio scoring:
- **G (Survival):** Runway, burn rate, revenue growth, NRR, execution metrics
- **U (Unpriced Upside):** Market exits, gross margin, CAC payback, LTV/CAC, founder quality
- **R (Realizability):** Pref overhang, participation terms, dilution risk, exit path, legal clarity

Confidence scores below 7 indicate proxy/inferred metrics.

## Dependencies

```
pandas, numpy, pdfplumber, scikit-learn, boto3
```

```bash
conda activate nazca
pip install pandas numpy pdfplumber scikit-learn boto3
```

## Environment Variables (DB/AI scripts only)

```
RDS_HOST, RDS_DATABASE, RDS_USERNAME, RDS_PASSWORD, RDS_PORT
OPENAI_API_KEY, HILOS_API_KEY, HILOS_API_URL
```

Not needed for extraction or ML scripts.

## Related Documentation

- `documentation/Nazca_Governance_Blueprint_v1.md` — RBAC, roles, 8-week roadmap
- `documentation/Nazca_Technical_Specification_v2.md` — System architecture, workflow specs
- `documentation/Data_Science_Workflow_Integration_Framework_extended.md` — API reference for Workflows 5A/5B/Market