import pandas as pd
import numpy as np

# Load calculated data
gur_df = pd.read_excel('gur_metrics_calculated.xlsx')
layer1_df = pd.read_excel('sec_layer1_extracted_data.xlsx')

# Reference columns
reference_cols = [
    'company', 'fund', 'stage', 'memo_date', 'round',
    'amount_raised_usd', 'valuation_cap_usd', 
    'nazca_investment_usd', 'nazca_stake_pct',
    'runway_months', 'net_burn_usd_m', 'burn_multiple',
    'revenue_qoq_growth', 'nrr', 'top3_customer_share',
    'milestones_hit_rate', 'c_level_turnover_12m', 'dso_days',
    'downround_risk_proxy', 'legal_litigation_count_24m',
    'regulatory_fines_usd_24m', 'regulated_revenue_share',
    'jurisdiction_risk_score', 'substitution_risk_score',
    'negative_press_events_12m', 'trust_compliance_incidents_24m',
    'founder_controversy_flag', 'key_person_risk_score',
    'comparable_exits_36m', 'active_acquirers_24m',
    'multiple_gap_vs_peer_p90', 'sector_cycle_position_score',
    'market_growth_cagr_3y', 'pricing_power_index', 
    'gross_margin', 'cac_payback_m', 'ltv_cac',
    'binary_dependency_flag', 'cap_intensity', 'nps_score',
    'founder_track_record_score', 'founder_talent_magnet_score',
    'pref_overhang_ratio', 'participating_flag',
    'senior_debt_ratio', 'need_to_raise_ratio',
    'ownership_resilience', 'exit_path_score',
    'governance_exit_score', 'contracts_audited_flag',
    'ip_ownership_clarity_score', 'buyer_universe_depth',
    'brand_strength_index', 'syndicate_trust_score'
]

# Calculate dso_days
for _, row in gur_df.iterrows():
    ticker = row['ticker']
    ticker_layer1 = layer1_df[layer1_df['ticker'] == ticker]
    if len(ticker_layer1) > 0:
        ar_cols = [c for c in layer1_df.columns if 'receiv' in c.lower()]
        rev_cols = [c for c in layer1_df.columns if 'revenue' in c.lower()]
        ar_value = None
        for col in ar_cols:
            val = ticker_layer1.iloc[0].get(col)
            if pd.notna(val) and isinstance(val, (int, float)):
                ar_value = val
                break
        rev_value = None
        for col in rev_cols:
            val = ticker_layer1.iloc[0].get(col)
            if pd.notna(val) and isinstance(val, (int, float)):
                rev_value = val
                break
        if ar_value and rev_value and rev_value > 0:
            dso = (ar_value / rev_value) * 365
            gur_df.loc[gur_df['ticker'] == ticker, 'dso_days'] = dso

# Create final dataframe
final_list = []
for _, row in gur_df.iterrows():
    new_row = {}
    new_row['company'] = row['ticker']
    new_row['fund'] = None
    new_row['stage'] = 'Public'
    new_row['memo_date'] = row['calculation_date']
    new_row['round'] = 'N/A'
    new_row['amount_raised_usd'] = None
    new_row['valuation_cap_usd'] = None
    new_row['nazca_investment_usd'] = None
    new_row['nazca_stake_pct'] = None
    for col in row.index:
        if col not in ['ticker', 'calculation_date']:
            new_row[col] = row[col]
    final_list.append(new_row)

final_df = pd.DataFrame(final_list)
output_df = final_df[reference_cols].copy()

# Save Excel
filename = 'gur_sec_companies_complete_with_metadata.xlsx'
output_df.to_excel(filename, index=False, engine='openpyxl')

print(f"Created: {filename}")
print(f"Shape: {output_df.shape}")

# Coverage
gur_cols = reference_cols[9:]
covered = {col: output_df[col].notna().sum() for col in gur_cols}
print("\nGUR Metrics Coverage:")
for col, count in sorted(covered.items(), key=lambda x: -x[1]):
    if count > 0:
        print(f"  {col}: {count}/6")
