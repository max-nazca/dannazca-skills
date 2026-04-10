#!/usr/bin/env python3
"""Normalize SEC-extracted financial statements into the GUR 45-variable framework.

Creates MethExtract-style outputs:
- per ticker + period row in GUR_Data
- per ticker + period + variable rows in Metadata

Important: Many GUR variables are not observable from SEC financial statements alone.
Those are left null with a documented `source`, `confidence_score_0_10`, and rationale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd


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
    # ETFs (likely no issuer financial statements available via this path)
    "SOXX",
    "CIBR",
    "HACK",
]
MONTHS_BACK = 36

SEC_Q_PATH = "/Users/dannazca/Factory/sec_financial_statements_quarterly.csv"
SEC_A_PATH = "/Users/dannazca/Factory/sec_financial_statements_annual.csv"

OUT_DIR = "/Users/dannazca/Factory/outputs/gur_extraction"


GUR_VARIABLES = [
    # Survival (G)
    "runway_months",
    "net_burn_usd_m",
    "burn_multiple",
    "revenue_qoq_growth",
    "nrr",
    "top3_customer_share",
    "milestones_hit_rate",
    "c_level_turnover_12m",
    "dso_days",
    "downround_risk_proxy",
    "legal_litigation_count_24m",
    "regulatory_fines_usd_24m",
    "regulated_revenue_share",
    "jurisdiction_risk_score",
    "substitution_risk_score",
    "negative_press_events_12m",
    "trust_compliance_incidents_24m",
    "founder_controversy_flag",
    "key_person_risk_score",
    # Unpriced Upside (U)
    "comparable_exits_36m",
    "active_acquirers_24m",
    "multiple_gap_vs_peer_p90",
    "sector_cycle_position_score",
    "market_growth_cagr_3y",
    "pricing_power_index",
    "gross_margin",
    "cac_payback_m",
    "ltv_cac",
    "binary_dependency_flag",
    "cap_intensity",
    "nps_score",
    "founder_track_record_score",
    "founder_talent_magnet_score",
    # Realizability (R)
    "pref_overhang_ratio",
    "participating_flag",
    "senior_debt_ratio",
    "need_to_raise_ratio",
    "ownership_resilience",
    "exit_path_score",
    "governance_exit_score",
    "contracts_audited_flag",
    "ip_ownership_clarity_score",
    "buyer_universe_depth",
    "brand_strength_index",
    "syndicate_trust_score",
]


GROUP_CATEGORY = {
    # survival_G
    "runway_months": ("survival_G", "liquidez"),
    "net_burn_usd_m": ("survival_G", "liquidez"),
    "burn_multiple": ("survival_G", "liquidez"),
    "revenue_qoq_growth": ("survival_G", "traccion"),
    "nrr": ("survival_G", "traccion"),
    "top3_customer_share": ("survival_G", "traccion"),
    "milestones_hit_rate": ("survival_G", "ejecucion"),
    "c_level_turnover_12m": ("survival_G", "ejecucion"),
    "dso_days": ("survival_G", "stress"),
    "downround_risk_proxy": ("survival_G", "stress"),
    "legal_litigation_count_24m": ("survival_G", "legal_regulatorio"),
    "regulatory_fines_usd_24m": ("survival_G", "legal_regulatorio"),
    "regulated_revenue_share": ("survival_G", "legal_regulatorio"),
    "jurisdiction_risk_score": ("survival_G", "legal_regulatorio"),
    "substitution_risk_score": ("survival_G", "mercado"),
    "negative_press_events_12m": ("survival_G", "reputacion_empresa"),
    "trust_compliance_incidents_24m": ("survival_G", "reputacion_empresa"),
    "founder_controversy_flag": ("survival_G", "reputacion_founder"),
    "key_person_risk_score": ("survival_G", "reputacion_founder"),
    # unpriced_upside_U
    "comparable_exits_36m": ("unpriced_upside_U", "mercado"),
    "active_acquirers_24m": ("unpriced_upside_U", "mercado"),
    "multiple_gap_vs_peer_p90": ("unpriced_upside_U", "mercado"),
    "sector_cycle_position_score": ("unpriced_upside_U", "mercado"),
    "market_growth_cagr_3y": ("unpriced_upside_U", "mercado"),
    "pricing_power_index": ("unpriced_upside_U", "mercado"),
    "gross_margin": ("unpriced_upside_U", "unit_economics"),
    "cac_payback_m": ("unpriced_upside_U", "unit_economics"),
    "ltv_cac": ("unpriced_upside_U", "unit_economics"),
    "binary_dependency_flag": ("unpriced_upside_U", "supuestos"),
    "cap_intensity": ("unpriced_upside_U", "supuestos"),
    "nps_score": ("unpriced_upside_U", "reputacion_empresa"),
    "founder_track_record_score": ("unpriced_upside_U", "reputacion_founder"),
    "founder_talent_magnet_score": ("unpriced_upside_U", "reputacion_founder"),
    # realizability_R
    "pref_overhang_ratio": ("realizability_R", "term_sheet"),
    "participating_flag": ("realizability_R", "term_sheet"),
    "senior_debt_ratio": ("realizability_R", "term_sheet"),
    "need_to_raise_ratio": ("realizability_R", "dilucion"),
    "ownership_resilience": ("realizability_R", "dilucion"),
    "exit_path_score": ("realizability_R", "liquidez"),
    "governance_exit_score": ("realizability_R", "gobernanza"),
    "contracts_audited_flag": ("realizability_R", "legal_regulatorio"),
    "ip_ownership_clarity_score": ("realizability_R", "legal_regulatorio"),
    "buyer_universe_depth": ("realizability_R", "mercado"),
    "brand_strength_index": ("realizability_R", "reputacion_empresa"),
    "syndicate_trust_score": ("realizability_R", "reputacion_founder"),
}


@dataclass(frozen=True)
class VarResult:
    value: Any
    source: str
    confidence_score_0_10: float | None
    confidence_rationale: str
    evidence: str


def _pick(df: pd.DataFrame, ticker: str, period_end: pd.Timestamp, statement: str, label_contains: list[str]) -> float | None:
    sub = df[(df["ticker"] == ticker) & (pd.to_datetime(df["period_end"]) == period_end) & (df["statement"] == statement)].copy()
    if sub.empty:
        return None
    for s in label_contains:
        m = sub[sub["label"].astype(str).str.contains(s, case=False, na=False)]
        if not m.empty:
            # take the first match (best-effort)
            return float(m.iloc[0]["value"])
    return None


def compute_vars_quarterly(sec_q: pd.DataFrame, ticker: str, period_end: pd.Timestamp) -> dict[str, VarResult]:
    # Directly observable financial metrics
    revenue = _pick(sec_q, ticker, period_end, "income_statement", ["Net sales", "Total revenue", "Revenues"])
    gross_profit = _pick(sec_q, ticker, period_end, "income_statement", ["Gross profit"])
    cfo = _pick(sec_q, ticker, period_end, "cash_flow", ["Net cash provided by operating activities", "Cash generated by operating activities"])
    capex = _pick(sec_q, ticker, period_end, "cash_flow", ["Payments for acquisition of property, plant and equipment", "Purchases of property and equipment", "Additions to property and equipment"])
    debt_lt = _pick(sec_q, ticker, period_end, "balance_sheet", ["Long-term debt", "Long term debt"])
    equity = _pick(sec_q, ticker, period_end, "balance_sheet", ["Total stockholders' equity", "Total shareholders' equity", "Total equity"])
    ar = _pick(sec_q, ticker, period_end, "balance_sheet", ["Accounts receivable"])

    out: dict[str, VarResult] = {}

    # gross_margin
    if revenue and gross_profit is not None and revenue != 0:
        gm = gross_profit / revenue
        out["gross_margin"] = VarResult(
            value=gm,
            source="sec_financial_statements_quarterly",
            confidence_score_0_10=8.0,
            confidence_rationale="Directly computed from SEC income statement (gross profit / revenue) for the same quarter.",
            evidence=f"gross_profit={gross_profit}, revenue={revenue}",
        )
    else:
        out["gross_margin"] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=None,
            confidence_rationale="Missing revenue and/or gross profit lines for this issuer/period in extracted statement table.",
            evidence="",
        )

    # revenue_qoq_growth
    # compute using prior quarter revenue
    prev_period = (period_end - pd.offsets.QuarterEnd(1)).normalize()
    prev_rev = _pick(sec_q, ticker, prev_period, "income_statement", ["Net sales", "Total revenue", "Revenues"])
    if revenue is not None and prev_rev is not None and prev_rev != 0:
        out["revenue_qoq_growth"] = VarResult(
            value=(revenue - prev_rev) / prev_rev,
            source="calculated_from_sec_quarterly",
            confidence_score_0_10=7.0,
            confidence_rationale="Calculated from consecutive quarter revenue values from SEC statements.",
            evidence=f"revenue_t={revenue}, revenue_t-1={prev_rev}",
        )
    else:
        out["revenue_qoq_growth"] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=None,
            confidence_rationale="Prior-quarter revenue not available in extracted series for this issuer.",
            evidence="",
        )

    # net_burn_usd_m (proxy): if CFO is negative, burn ~= -CFO / 3 months
    if cfo is not None and cfo < 0:
        out["net_burn_usd_m"] = VarResult(
            value=((-cfo) / 3.0) / 1e6,
            source="inferred_from_sec_cashflow",
            confidence_score_0_10=4.0,
            confidence_rationale="Proxy burn: uses quarterly operating cash flow (CFO). True burn differs due to financing/investing timing and working capital seasonality.",
            evidence=f"CFO_quarter={cfo}",
        )
    else:
        out["net_burn_usd_m"] = VarResult(
            value=0.0 if (cfo is not None and cfo >= 0) else None,
            source="inferred_from_sec_cashflow" if cfo is not None else "not_available_from_sec_statements",
            confidence_score_0_10=4.0 if cfo is not None else None,
            confidence_rationale="If CFO is positive, net burn proxy is 0. This is not equivalent to startup-style burn; use with caution.",
            evidence=f"CFO_quarter={cfo}" if cfo is not None else "",
        )

    # cap_intensity (proxy): capex / revenue
    if capex is not None and revenue is not None and revenue != 0:
        out["cap_intensity"] = VarResult(
            value=abs(capex) / revenue,
            source="calculated_from_sec_quarterly",
            confidence_score_0_10=6.0,
            confidence_rationale="Proxy cap intensity using CAPEX line item divided by revenue. CAPEX label varies; selection is best-effort.",
            evidence=f"capex={capex}, revenue={revenue}",
        )
    else:
        out["cap_intensity"] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=None,
            confidence_rationale="CAPEX and/or revenue line not found for this quarter in extracted tables.",
            evidence="",
        )

    # senior_debt_ratio (proxy): long-term debt / equity
    if debt_lt is not None and equity is not None and equity != 0:
        out["senior_debt_ratio"] = VarResult(
            value=debt_lt / equity,
            source="calculated_from_sec_quarterly",
            confidence_score_0_10=6.0,
            confidence_rationale="Proxy using long-term debt divided by total equity from SEC balance sheet.",
            evidence=f"long_term_debt={debt_lt}, equity={equity}",
        )
    else:
        out["senior_debt_ratio"] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=None,
            confidence_rationale="Debt and/or equity line not found for this quarter.",
            evidence="",
        )

    # dso_days (proxy): AR / revenue * 90
    if ar is not None and revenue is not None and revenue != 0:
        out["dso_days"] = VarResult(
            value=(ar / revenue) * 90.0,
            source="inferred_from_sec_balance_sheet_income",
            confidence_score_0_10=5.0,
            confidence_rationale="DSO proxy using quarter-end accounts receivable and quarterly revenue; ignores billing mix and deferred revenue dynamics.",
            evidence=f"AR={ar}, revenue={revenue}",
        )
    else:
        out["dso_days"] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=None,
            confidence_rationale="Accounts receivable and/or revenue not found.",
            evidence="",
        )

    # burn_multiple: if CFO negative and revenue growth positive, approximate burn multiple
    rev_growth = out["revenue_qoq_growth"].value
    if cfo is not None and cfo < 0 and isinstance(rev_growth, (int, float)) and rev_growth > 0 and revenue is not None:
        # quarterly burn / quarterly revenue increase
        delta_rev = revenue - (prev_rev or 0)
        if delta_rev > 0:
            out["burn_multiple"] = VarResult(
                value=((-cfo) / delta_rev),
                source="inferred_from_sec_cashflow_income",
                confidence_score_0_10=3.0,
                confidence_rationale="Rough burn multiple proxy: uses CFO as burn and revenue delta quarter-over-quarter; not comparable to SaaS burn multiple definitions.",
                evidence=f"CFO={cfo}, revenue_t={revenue}, revenue_t-1={prev_rev}",
            )
        else:
            out["burn_multiple"] = VarResult(None, "not_available_from_sec_statements", None, "Revenue delta non-positive.", "")
    else:
        out["burn_multiple"] = VarResult(None, "not_available_from_sec_statements", None, "Insufficient data or issuer not in burn regime.", "")

    # runway_months cannot be computed for public companies without cash + burn definition; keep null
    out["runway_months"] = VarResult(
        value=None,
        source="not_applicable_public_company",
        confidence_score_0_10=None,
        confidence_rationale="Runway is a startup liquidity construct; for public issuers it is not directly applicable from statements without a burn model.",
        evidence="",
    )

    # Variables not derivable from financial statements alone
    for v in GUR_VARIABLES:
        if v in out:
            continue
        out[v] = VarResult(
            value=None,
            source="not_available_from_sec_statements",
            confidence_score_0_10=0.0,
            confidence_rationale="Not observable from SEC financial statements; requires customer analytics, cap table/terms, governance, market, or reputational datasets.",
            evidence="",
        )

    return out


def make_outputs(sec_df: pd.DataFrame, freq_label: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    sec_df = sec_df.copy()
    sec_df["period_end"] = pd.to_datetime(sec_df["period_end"]).dt.normalize()

    cutoff = (pd.Timestamp.today(tz="UTC").normalize() - pd.DateOffset(months=MONTHS_BACK)).tz_localize(None)
    sec_df = sec_df[sec_df["period_end"] >= cutoff]
    sec_df = sec_df[sec_df["ticker"].isin(TICKERS)]

    periods = (
        sec_df[["ticker", "period_end"]]
        .drop_duplicates()
        .sort_values(["ticker", "period_end"])
        .reset_index(drop=True)
    )

    data_rows = []
    meta_rows = []
    extraction_date = datetime.now(timezone.utc).date().isoformat()

    for _, r in periods.iterrows():
        ticker = r["ticker"]
        period_end = r["period_end"]

        vars_map = compute_vars_quarterly(sec_df, ticker, period_end) if freq_label == "quarterly" else {}
        if freq_label == "annual":
            # For annual, reuse quarterly computation logic on annual statement tables
            vars_map = compute_vars_quarterly(sec_df, ticker, period_end)

        base = {
            "company": ticker,
            "fund": "SEC_PUBLIC",
            "stage": "public",
            "memo_date": period_end.date().isoformat(),
            "round": "N/A",
            "amount_raised_usd": None,
            "valuation_cap_usd": None,
            "nazca_investment_usd": None,
            "nazca_stake_pct": None,
            "sec_freq": freq_label,
            "period_end": period_end.date().isoformat(),
            "extraction_date": extraction_date,
        }

        gur_row = dict(base)
        for v in GUR_VARIABLES:
            gur_row[v] = vars_map[v].value
        data_rows.append(gur_row)

        for v in GUR_VARIABLES:
            group, category = GROUP_CATEGORY[v]
            vr = vars_map[v]
            meta_rows.append(
                {
                    "company": ticker,
                    "group": group,
                    "category": category,
                    "variable": v,
                    "value": vr.value,
                    "source": vr.source,
                    "confidence_score_0_10": vr.confidence_score_0_10,
                    "confidence_rationale": vr.confidence_rationale,
                    "evidence": vr.evidence,
                    "memo_date": period_end.date().isoformat(),
                    "round": "N/A",
                    "sec_freq": freq_label,
                    "period_end": period_end.date().isoformat(),
                    "extraction_date": extraction_date,
                }
            )

    gur_df = pd.DataFrame(data_rows)
    meta_df = pd.DataFrame(meta_rows)
    return gur_df, meta_df


def main() -> int:
    sec_q = pd.read_csv(SEC_Q_PATH)
    sec_a = pd.read_csv(SEC_A_PATH)

    gur_q, meta_q = make_outputs(sec_q, "quarterly")
    gur_a, meta_a = make_outputs(sec_a, "annual")

    q_xlsx = f"{OUT_DIR}/sec_public_quarterly_gur_normalized.xlsx"
    a_xlsx = f"{OUT_DIR}/sec_public_annual_gur_normalized.xlsx"

    with pd.ExcelWriter(q_xlsx, engine="openpyxl") as w:
        gur_q.to_excel(w, sheet_name="GUR_Data", index=False)
        meta_q.to_excel(w, sheet_name="Metadata", index=False)

    with pd.ExcelWriter(a_xlsx, engine="openpyxl") as w:
        gur_a.to_excel(w, sheet_name="GUR_Data", index=False)
        meta_a.to_excel(w, sheet_name="Metadata", index=False)

    print("Wrote:")
    print(f"  {q_xlsx}  (rows: {len(gur_q)}, meta: {len(meta_q)})")
    print(f"  {a_xlsx}  (rows: {len(gur_a)}, meta: {len(meta_a)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
