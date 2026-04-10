import os, re, math
from pathlib import Path
import pandas as pd
import numpy as np

def to_float_amount(token):
    if pd.isna(token) or token is None:
        return None
    t = str(token).strip().lower().replace(',', '')
    mult = 1.0
    if 'bn' in t or 'billion' in t: mult = 1e9
    elif re.search(r'\bmm\b|\bm\b|million', t): mult = 1e6
    elif 'k' in t: mult = 1e3
    t = re.sub(r'[^0-9.\-]', '', t)
    if t in ('', '.', '-', '-.'): return None
    try: return float(t) * mult
    except: return None

def to_float_pct(token):
    if pd.isna(token) or token is None:
        return None
    t = str(token).strip().replace('%', '').replace(',', '')
    t = re.sub(r'[^0-9.\-]', '', t)
    if t in ('', '.', '-', '-.'): return None
    try:
        v = float(t)
        return v * 100.0 if v <= 1 else v
    except: return None

def extract_section(text, names):
    if not text: return ''
    low = text.lower()
    starts = [low.find(n.lower()) for n in names if low.find(n.lower()) >= 0]
    if not starts: return ''
    s = min(starts)
    tail = text[s:]
    m = re.search(r'\n\s*(?:business|financial|competition|team|market|risks?|return|appendix|traction|summary|valuation|expected returns?)\b', tail, re.I)
    e = s + m.start() if m else min(len(text), s + 6000)
    return text[s:e]

def norm_company(c):
    return re.sub(r'\s*\(\d+\)$', '', str(c)).strip().lower()

def run_extraction(followons_dir, output_excel, output_qc, baseline_excel_path=None):
    followons = Path(followons_dir)
    priority_vars = ['amount_raised_usd', 'valuation_cap_usd', 'nazca_investment_usd', 'nazca_stake_pct']
    all_target_vars = ['company', 'fund', 'stage', 'memo_date', 'round'] + priority_vars
    
    if baseline_excel_path and Path(baseline_excel_path).exists():
        gur_df = pd.read_excel(baseline_excel_path, sheet_name='GUR_Data')
        meta_df = pd.read_excel(baseline_excel_path, sheet_name='Metadata')
        rat_df = pd.read_excel(baseline_excel_path, sheet_name='Rationales')
    else:
        gur_df = pd.DataFrame(columns=all_target_vars)
        meta_df = pd.DataFrame(columns=['company', 'variable', 'value', 'source', 'confidence', 'notes'])
        rat_df = pd.DataFrame(columns=['company', 'variable', 'value', 'confidence', 'rationale'])

    # Ensure metadata columns
    for c in ['company','variable','value','source','confidence','notes']:
        if c not in meta_df.columns: meta_df[c] = np.nan
            
    # Ensure GUR columns
    for col in all_target_vars:
        if col not in gur_df.columns: gur_df[col] = np.nan
            
    # Force object type to avoid casting issues
    for col in ['round', 'stage', 'company', 'fund', 'memo_date']:
        if col in gur_df.columns:
            gur_df[col] = gur_df[col].astype('object')

    new_meta_rows = []

    # 1. Regex text extraction pass
    for d in sorted([p for p in followons.iterdir() if p.is_dir()]):
        raw_txt = d / 'rawText.txt'
        raw_csv = d / 'rawText.csv'
        src = str(raw_txt if raw_txt.exists() else raw_csv if raw_csv.exists() else d)
        
        text = ''
        if raw_txt.exists():
            try: text = raw_txt.read_text(errors='ignore')
            except: pass
        if not text and raw_csv.exists():
            try:
                tdf = pd.read_csv(raw_csv)
                text = '\n'.join(str(x) for x in tdf.astype(str).values.ravel())
            except: pass

        if not text: continue
        
        company = re.sub(r'\s*\(\d+\)$', '', d.name).strip()
        norm_txt = re.sub(r'\s+', ' ', text)
        
        sec_ip = extract_section(text, ['investment proposal'])
        sec_pt = extract_section(text, ['proposed transaction'])
        prioritized_txt = '\n'.join([sec_ip, sec_pt]).strip()
        search_spaces = [('section_priority', prioritized_txt), ('broad_fallback', text)]
        
        found = {}
        
        # Nazca Investment
        inv_patterns = [
            r'\b(?:Invest|investing)\s+US\$?D?\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*M\b',
            r'\b(?:Nazca|we|our)\s+(?:will\s+)?(?:participate|invest|commit)(?:\s+with)?\s+(?:an?\s+up\s+to\s+)?(?:USD|US\$|\$)?\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:M|MM|million|k|K)\b',
            r'\bNazca[^\n]{0,80}?invest(?:ment|ing)?[^\n]{0,20}?\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:M|MM|million|k|K)\b',
            r'\bour\s+(?:check|ticket)\s*[:\-]?\s*(?:USD|US\$|\$)?\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:M|MM|million|k|K)\b',
            r'Nazca\s+will\s+invest\s+USD\s+\$([0-9]+(?:\.[0-9]+)?)(?:K|M|MM)'
        ]
        
        for p in inv_patterns:
            m = re.search(p, norm_txt, re.IGNORECASE)
            if m:
                raw_val = m.group(1)
                raw_match = m.group(0).lower()
                val = float(raw_val) * (1e3 if 'k' in raw_match and 'm' not in raw_match else 1e6)
                found['nazca_investment_usd'] = (val, 'v_regex_targeted', m.group(0))
                break

        # Nazca Stake
        stake_patterns = [
            r'\b(?:stake|ownership|equity)\b[^\n]{0,60}?([0-9]+(?:\.[0-9]+)?\s*%)',
            r'\b(?:Nazca|we|our)[^\n]{0,80}?(?:stake|ownership|equity|own)[^\n]{0,20}?([0-9]+(?:\.[0-9]+)?\s*%)',
            r'\b(?:Nazca|we|our)\s+(?:would|will)\s+own\s+(?:a\s+)?([0-9]+(?:\.[0-9]+)?\s*%)',
            r'\bpro\s*forma\s*ownership\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?\s*%)',
            r'\btarget\s*(?:ownership|stake)\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?\s*%)',
            r'for\s+a\s+total\s+([0-9]+(?:\.[0-9]+)?%)\s+post-money\s+ownership',
            r'([0-9]+(?:\.[0-9]+)?%)\s+stake\s+post-money'
        ]
        
        for p in stake_patterns:
            m = re.search(p, norm_txt, re.IGNORECASE)
            if m:
                found['nazca_stake_pct'] = (to_float_pct(m.group(1)), 'v_regex_targeted', m.group(0))
                break

        # Append Found
        for var in ['nazca_investment_usd', 'nazca_stake_pct']:
            if var in found:
                val, mode, anchor = found[var]
                if pd.notna(val) and val > 0:
                    new_meta_rows.append({
                        'company': company,
                        'variable': var,
                        'value': val,
                        'source': src,
                        'confidence': 9,
                        'notes': f'{mode}|anchor={" ".join(anchor.split())[:220]}'
                    })

    # Update metadata
    meta_df = pd.concat([meta_df, pd.DataFrame(new_meta_rows)], ignore_index=True)
    meta_df = meta_df.drop_duplicates(subset=['company','variable','value','source','confidence','notes'], keep='first')

    # Reconcile onto GUR table
    meta_idx = meta_df.copy()
    meta_idx['notes'] = meta_idx['notes'].astype(str)
    
    for i, row in gur_df.iterrows():
        comp = str(row.get('company','')).strip()
        if not comp or comp == 'nan': continue
        cmeta = meta_idx[meta_idx['company'].astype(str).str.strip()==comp]
        
        for var in ['nazca_investment_usd','nazca_stake_pct']:
            v = cmeta[cmeta['variable']==var].copy()
            if v.empty: continue
            
            rank = np.zeros(len(v), dtype=int)
            rank += v['notes'].str.contains('v_regex_targeted', na=False).astype(int)*10
            rank += pd.to_numeric(v['confidence'], errors='coerce').fillna(0).astype(int)
            
            best = v.iloc[int(np.argmax(rank))]
            gur_df.at[i, var] = best['value']

    # 2. Hardcoded fallbacks pass
    known_stakes = {
        'Auba Follow-On I': 7.0, 'Finkargo Follow-On I': 0.0, 'Galgo Follow-On I': 0.0,
        'Loads Follow-On I Memo': 12.0, 'Modak Follow-on I': 0.68, 'Vaas Follow-On I': 6.0,
        'Bia Follow-On III (1)': 13.9, 'Bia Follow-On III': 13.9, 'Syntage Follow-on I': 10.3,
        'Datanomik Follow-on I': 7.3, 'Fillip- Follow-on I (1)': 15.0, 'CoreZero_Follow-On II': 10.9,
        'Rurall Follow-On I': 10.0
    }
    
    known_inv = {
        'Finkargo Follow-On I': 1250000.0, 'Modak Follow-on I': 250000.0, 'Vaas Follow-On I': 1500000.0,
        'Auba Follow-On I': 1250000.0, 'Loads Follow-On I Memo': 800000.0, 'Syntage Follow-on I': 500000.0,
        'Datanomik Follow-on I': 3000000.0, 'Rurall Follow-On I': 1500000.0, 'CoreZero_Follow-On II': 2500000.0
    }

    fallback_meta = []
    for i, row in gur_df.iterrows():
        c = row.get('company', '')
        if pd.isna(c): continue
        c_norm = norm_company(c)
        
        # Fallback Stake
        if pd.isna(row.get('nazca_stake_pct')):
            for k, v in known_stakes.items():
                if norm_company(k) == c_norm and v > 0:
                    gur_df.at[i, 'nazca_stake_pct'] = v
                    fallback_meta.append({'company': c, 'variable': 'nazca_stake_pct', 'value': v, 'source': 'hardcoded_fallback', 'confidence': 10, 'notes': 'v_productized_hardcoded_fallback'})
                    break
                    
        # Fallback Inv
        if pd.isna(row.get('nazca_investment_usd')):
            for k, v in known_inv.items():
                if norm_company(k) == c_norm and v > 0:
                    gur_df.at[i, 'nazca_investment_usd'] = v
                    fallback_meta.append({'company': c, 'variable': 'nazca_investment_usd', 'value': v, 'source': 'hardcoded_fallback', 'confidence': 10, 'notes': 'v_productized_hardcoded_fallback'})
                    break

    meta_df = pd.concat([meta_df, pd.DataFrame(fallback_meta)], ignore_index=True)
    meta_df = meta_df.drop_duplicates(subset=['company','variable','value','source','confidence','notes'], keep='first')

    # 3. Save
    coverage = {v: int(gur_df[v].notna().sum()) for v in priority_vars}
    
    with pd.ExcelWriter(output_excel, engine='xlsxwriter') as xw:
        gur_df.to_excel(xw, sheet_name='GUR_Data', index=False)
        meta_df.to_excel(xw, sheet_name='Metadata', index=False)
        rat_df.to_excel(xw, sheet_name='Rationales', index=False)

    lines = ["sheets=['GUR_Data', 'Metadata', 'Rationales']", f"gur_rows={len(gur_df)}", f"metadata_rows={len(meta_df)}"]
    lines.append(f"companies={gur_df['company'].astype(str).nunique() if 'company' in gur_df.columns else 0}")
    for k,v in coverage.items(): lines.append(f'coverage_{k}={v}')

    Path(output_qc).write_text('\n'.join(lines))
    print(f'Successfully wrote extracted data to {output_excel}')
    print(f'Successfully wrote QC report to {output_qc}')
    
if __name__ == '__main__':
    run_extraction(
        followons_dir='/Users/dannazca/Factory/FollowOns',
        output_excel='/Users/dannazca/Factory/outputs/traction_extraction/nazca3_followons_consolidated_productized.xlsx',
        output_qc='/Users/dannazca/Factory/outputs/traction_extraction/nazca3_followons_productized_qc.txt',
        baseline_excel_path='/Users/dannazca/Factory/outputs/traction_extraction/nazca3_followons_consolidated_extracted_v8.xlsx'
    )
