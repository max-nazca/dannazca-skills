"""
run_pipeline.py
---------------
Runs the full data extraction and ML pipeline in sequence.

Steps:
  1. Extract KPIs from investment memo PDFs
  2. Extract financials from quarterly fund reports
  3. Merge Excel data into a single CSV
  4. Clean data (drop sparse columns + null targets)
  5. Run ML models (cross-validated regression)

Usage:
    python run_pipeline.py            # run all steps
    python run_pipeline.py --from 3   # start from step 3 (skip extraction)
    python run_pipeline.py --only 5   # run only step 5 (ML)
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent

STEPS = [
    ("Extract KPIs from memo PDFs",       HERE / "pdf_kpi_extractor_v1.py"),
    ("Extract financials from fund reports", HERE / "fund_report_extractor.py"),
    ("Merge Excel data into CSV",          HERE / "prepare_sagemaker_csv.py"),
    ("Clean data for ML",                  HERE / "clean_for_sagemaker.py"),
    ("Run ML models",                      HERE / "run_pycaret.py"),
]


def run_step(number: int, name: str, script: Path) -> bool:
    """Run a single pipeline step. Returns True on success."""
    print(f"\n{'='*60}")
    print(f"  Step {number}/{len(STEPS)}: {name}")
    print(f"  Script: {script.name}")
    print(f"{'='*60}\n")

    if not script.exists():
        print(f"  SKIP — {script.name} not found")
        return False

    start = time.time()
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(HERE),
    )
    elapsed = time.time() - start

    if result.returncode == 0:
        print(f"\n  OK ({elapsed:.1f}s)")
        return True
    else:
        print(f"\n  FAILED (exit code {result.returncode}, {elapsed:.1f}s)")
        return False


def main():
    parser = argparse.ArgumentParser(description="Run Nazca data pipeline")
    parser.add_argument("--from", type=int, dest="start", default=1,
                        help="Start from step N (1-5)")
    parser.add_argument("--only", type=int, default=None,
                        help="Run only step N")
    args = parser.parse_args()

    if args.only:
        steps_to_run = [args.only]
    else:
        steps_to_run = list(range(args.start, len(STEPS) + 1))

    print(f"Nazca Data Pipeline — {len(steps_to_run)} step(s) to run")
    print(f"Python: {sys.executable}")

    results = {}
    for i in steps_to_run:
        if i < 1 or i > len(STEPS):
            print(f"  Invalid step {i}, skipping")
            continue
        name, script = STEPS[i - 1]
        ok = run_step(i, name, script)
        results[i] = ok
        if not ok and args.only is None:
            print(f"\n  Step {i} failed — stopping pipeline.")
            print("  Use --from {0} to resume from this step.".format(i))
            break

    print(f"\n{'='*60}")
    print("  Pipeline Summary")
    print(f"{'='*60}")
    for step_num, success in results.items():
        name = STEPS[step_num - 1][0]
        status = "OK" if success else "FAILED"
        print(f"  Step {step_num}: {name} — {status}")

    failed = [s for s, ok in results.items() if not ok]
    if failed:
        print(f"\n  {len(failed)} step(s) failed.")
        sys.exit(1)
    else:
        print(f"\n  All steps completed successfully.")


if __name__ == "__main__":
    main()
