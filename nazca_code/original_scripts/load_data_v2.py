"""
Idempotent loader for new long-format datasets (v2) with units and indicator catalog.

Datasets (CSV source: actualizacion_30:01:26):
- indicadores_financieros_nazca1/2/3.csv (fund metrics, long format)
- portafolio_snapshot_nazca1/2/3.csv (company metrics, long format)
- catalogo_indicadores.csv (indicator metadata)

Tables created (non-destructive, shadow v2):
- catalogo_indicadores (indicator_slug PK)
- fund_metrics_v2 (metric_id PK, long format, is_latest flag per fund)
- portfolio_companies_v2 (record_id PK, long format, is_latest per fund)

Behavior:
- Upserts (ON CONFLICT DO UPDATE), no drops/truncates.
- is_latest recalculated per fund_code on load (only latest as_of_date true for fund_metrics_v2; company snapshot rows marked latest=true after clearing prior flags per fund_code).

Usage:
    python load_data_v2.py
"""

import os
import re
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv


# ----------------------------------------------------------------------------
# Config & paths
# ----------------------------------------------------------------------------

load_dotenv('.env', override=True)
load_dotenv('.env.production', override=False)

DB_CONFIG = {
    'host': os.getenv('RDS_HOST'),
    'database': os.getenv('RDS_DATABASE', 'postgres'),
    'user': os.getenv('RDS_USERNAME'),
    'password': os.getenv('RDS_PASSWORD'),
    'port': os.getenv('RDS_PORT', 5432),
}

# Source folders (prioritize local; fallback to EC2 path)
DATA_DIR_LOCAL = Path('/Users/dannazca/FactoryTest/actualizacion_30:01:26')
DATA_DIR_EC2 = Path.home() / 'lp-agent-mvp' / 'actualizacion_30:01:26'
DATA_DIR = DATA_DIR_LOCAL if DATA_DIR_LOCAL.exists() else DATA_DIR_EC2

PROFILES_FILE_LOCAL = Path('/Users/dannazca/FactoryTest/fichas_empresas.csv')
PROFILES_FILE_EC2 = Path.home() / 'lp-agent-mvp' / 'fichas_empresas.csv'
PORTFOLIO_SNAPSHOT_DATE = os.getenv('PORTFOLIO_SNAPSHOT_DATE')


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def slugify(text: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '_', text.lower())
    slug = re.sub(r'_+', '_', slug).strip('_')
    return slug


# Known indicator slug aliases to align CSV variants with catalog
INDICATOR_ALIASES = {
    'net_cashflows': 'net_cashflow',  # CSV plural vs catalog singular
}


def _to_float_or_none(val):
    """Parse numeric strings with commas, percents, and x-suffix into float."""
    if val is None:
        return None

    # Preserve numeric types early
    if isinstance(val, (int, float)) and not pd.isna(val):
        return float(val)

    s = str(val).strip().replace('\u00a0', '').replace(' ', '')
    if s == '' or s.lower() in {'nan', 'none', '--'}:
        return None

    # Remove percent and x suffix
    s = s.replace('%', '').replace('x', '').replace('X', '')

    # Handle comma-as-decimal vs thousands
    if ',' in s and '.' not in s:
        # e.g., "1,25" -> "1.25"
        s = s.replace('.', '')
        s = s.replace(',', '.')
    elif ',' in s and '.' in s:
        # Decide which is decimal by last occurrence
        last_comma = s.rfind(',')
        last_dot = s.rfind('.')
        if last_comma > last_dot:
            # comma is decimal, dots are thousands
            s = s.replace('.', '')
            s = s.replace(',', '.')
        else:
            # dot is decimal, commas are thousands
            s = s.replace(',', '')
    else:
        # No commas or already standard
        pass

    try:
        return float(s)
    except Exception:
        return None


def get_conn():
    return psycopg2.connect(**DB_CONFIG)


def exec_sql(cur, stmt):
    cur.execute(stmt)


# ----------------------------------------------------------------------------
# DDL
# ----------------------------------------------------------------------------

CATALOGO_DDL = """
CREATE TABLE IF NOT EXISTS catalogo_indicadores (
    indicator_slug TEXT PRIMARY KEY,
    indicator_name TEXT NOT NULL,
    description TEXT,
    formula TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);
"""

FUND_METRICS_V2_DDL = """
CREATE TABLE IF NOT EXISTS fund_metrics_v2 (
    metric_id TEXT PRIMARY KEY,
    fund_name TEXT,
    fund_code TEXT,
    as_of_date DATE,
    indicator_slug TEXT,
    indicator_name TEXT,
    unit TEXT,
    value NUMERIC,
    is_latest BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    FOREIGN KEY (indicator_slug) REFERENCES catalogo_indicadores (indicator_slug) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_fund_metrics_v2_fund_date ON fund_metrics_v2(fund_code, as_of_date);
CREATE INDEX IF NOT EXISTS idx_fund_metrics_v2_indicator ON fund_metrics_v2(indicator_slug);
"""

PORTFOLIO_V2_DDL = """
CREATE TABLE IF NOT EXISTS portfolio_companies_v2 (
    record_id TEXT PRIMARY KEY,
    fund_name TEXT,
    fund_code TEXT,
    company_name TEXT,
    indicator_slug TEXT,
    indicator_name TEXT,
    unit TEXT,
    value NUMERIC,
    snapshot_date DATE,
    is_latest BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    FOREIGN KEY (indicator_slug) REFERENCES catalogo_indicadores (indicator_slug) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_portfolio_v2_company ON portfolio_companies_v2(LOWER(company_name));
CREATE INDEX IF NOT EXISTS idx_portfolio_v2_fund ON portfolio_companies_v2(fund_code);
"""


# ----------------------------------------------------------------------------
# Loaders
# ----------------------------------------------------------------------------

def load_catalogo_indicadores(conn):
    cur = conn.cursor()
    exec_sql(cur, CATALOGO_DDL)

    path = DATA_DIR / 'catalogo_indicadores.csv'
    df = pd.read_csv(path)
    df['indicator_slug'] = df['indicador'].apply(slugify)
    rows = list(
        df[['indicator_slug', 'indicador', 'descripcion', 'formula']]
        .itertuples(index=False, name=None)
    )

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO catalogo_indicadores (indicator_slug, indicator_name, description, formula)
        VALUES %s
        ON CONFLICT (indicator_slug) DO UPDATE SET
            indicator_name = EXCLUDED.indicator_name,
            description = EXCLUDED.description,
            formula = EXCLUDED.formula,
            updated_at = NOW()
        """,
        rows,
        page_size=500
    )
    conn.commit()
    cur.close()
    print(f"✅ catalogo_indicadores upserted: {len(rows)} rows")


def _ensure_catalog_slugs(conn, slugs_with_names):
    """Insert missing indicator slugs into catalog (name only) to satisfy FK."""
    cur = conn.cursor()
    cur.execute("SELECT indicator_slug FROM catalogo_indicadores")
    existing = {r[0] for r in cur.fetchall()}
    missing = [(s, n) for s, n in slugs_with_names if s not in existing]
    if missing:
        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO catalogo_indicadores (indicator_slug, indicator_name)
            VALUES %s
            ON CONFLICT (indicator_slug) DO NOTHING
            """,
            missing,
            page_size=200
        )
        conn.commit()
        print(f"ℹ️ Added {len(missing)} missing indicator slugs to catalog")
    cur.close()


def seed_catalog_from_files(conn):
    """Scan all CSVs for indicator names, insert missing slugs before FK inserts."""
    files = [
        DATA_DIR / 'indicadores_financieros_nazca1.csv',
        DATA_DIR / 'indicadores_financieros_nazca2.csv',
        DATA_DIR / 'indicadores_financieros_nazca3.csv',
        DATA_DIR / 'portafolio_snapshot_nazca1.csv',
        DATA_DIR / 'portafolio_snapshot_nazca2.csv',
        DATA_DIR / 'portafolio_snapshot_nazca3.csv',
    ]
    pairs = set()
    for path in files:
        if not path.exists():
            continue
        df = pd.read_csv(path)
        if 'indicador' in df.columns:
            names = df['indicador']
        elif 'Indicador' in df.columns:
            names = df['Indicador']
        else:
            continue
        for name in names.dropna().unique():
            pairs.add((slugify(str(name)), str(name)))
    if pairs:
        _ensure_catalog_slugs(conn, list(pairs))


def load_fund_metrics_v2(conn):
    cur = conn.cursor()
    exec_sql(cur, FUND_METRICS_V2_DDL)
    conn.commit()

    files = [
        ('N1', 'NAZCA I', DATA_DIR / 'indicadores_financieros_nazca1.csv'),
        ('N2', 'NAZCA II', DATA_DIR / 'indicadores_financieros_nazca2.csv'),
        ('N3', 'NAZCA III', DATA_DIR / 'indicadores_financieros_nazca3.csv'),
    ]

    total_rows = 0
    for fund_code, fund_name, path in files:
        if not path.exists():
            print(f"⚠️ Missing file: {path.name}")
            continue

        df = pd.read_csv(path)
        # Compute as_of_date and indicator slug
        df['as_of_date'] = pd.to_datetime(df['ano'].astype(int).astype(str) + '-' + df['mes'].astype(int).astype(str) + '-01').dt.date
        df['indicator_slug'] = df['indicador'].apply(lambda x: INDICATOR_ALIASES.get(slugify(str(x)), slugify(str(x))))

        # Ensure catalog contains all slugs encountered
        slug_pairs = list({(s, n) for s, n in zip(df['indicator_slug'], df['indicador'])})
        _ensure_catalog_slugs(conn, slug_pairs)

        # is_latest per fund_code by max as_of_date
        latest_date = df['as_of_date'].max()
        df['is_latest'] = df['as_of_date'] == latest_date

        # build metric_id
        df['metric_id'] = df.apply(
            lambda r: f"{fund_code}-{r['as_of_date']}-{r['indicator_slug']}", axis=1
        )

        # clear existing is_latest for this fund
        cur.execute("UPDATE fund_metrics_v2 SET is_latest = FALSE WHERE fund_code = %s", (fund_code,))

        rows = [
            (
                r.metric_id,
                fund_name,
                fund_code,
                r.as_of_date,
                r.indicator_slug,
                r.indicador,
                str(r.unidad) if pd.notna(r.unidad) else None,
                _to_float_or_none(r.valor),
                bool(r.is_latest),
            )
            for r in df.itertuples()
        ]

        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO fund_metrics_v2 (
                metric_id, fund_name, fund_code, as_of_date,
                indicator_slug, indicator_name, unit, value, is_latest
            ) VALUES %s
            ON CONFLICT (metric_id) DO UPDATE SET
                indicator_slug = EXCLUDED.indicator_slug,
                indicator_name = EXCLUDED.indicator_name,
                unit = EXCLUDED.unit,
                value = EXCLUDED.value,
                is_latest = EXCLUDED.is_latest,
                updated_at = NOW()
            """,
            rows,
            page_size=1000
        )
        total_rows += len(rows)
        print(f"✅ fund_metrics_v2 upserted for {fund_code}: {len(rows)} rows; latest={latest_date}")

    conn.commit()
    cur.close()
    print(f"✅ fund_metrics_v2 total rows processed: {total_rows}")


def load_portfolio_companies_v2(conn):
    cur = conn.cursor()
    exec_sql(cur, PORTFOLIO_V2_DDL)
    conn.commit()

    files = [
        ('N1', 'NAZCA I', DATA_DIR / 'portafolio_snapshot_nazca1.csv'),
        ('N2', 'NAZCA II', DATA_DIR / 'portafolio_snapshot_nazca2.csv'),
        ('N3', 'NAZCA III', DATA_DIR / 'portafolio_snapshot_nazca3.csv'),
    ]

    if PORTFOLIO_SNAPSHOT_DATE:
        try:
            target_snapshot_date = pd.to_datetime(PORTFOLIO_SNAPSHOT_DATE).date()
        except Exception:
            target_snapshot_date = date.today()
    else:
        target_snapshot_date = date.today()
    total_rows = 0
    for fund_code, fund_name, path in files:
        if not path.exists():
            print(f"⚠️ Missing file: {path.name}")
            continue

        df = pd.read_csv(path)
        df['indicator_slug'] = df['Indicador'].apply(lambda x: INDICATOR_ALIASES.get(slugify(str(x)), slugify(str(x))))

        # Convert value strings (handle percents/commas)
        df['value_num'] = df['Valor'].apply(_to_float_or_none)

        # Ensure catalog contains all slugs encountered
        slug_pairs = list({(s, n) for s, n in zip(df['indicator_slug'], df['Indicador'])})
        _ensure_catalog_slugs(conn, slug_pairs)
        df['record_id'] = df.apply(
            lambda r: f"{fund_code}-{slugify(r['Company'])}-{r['indicator_slug']}-{target_snapshot_date}", axis=1
        )

        # Clear is_latest for this fund
        cur.execute("UPDATE portfolio_companies_v2 SET is_latest = FALSE WHERE fund_code = %s", (fund_code,))

        rows = [
            (
                r.record_id,
                fund_name,
                fund_code,
                r.Company,
                r.indicator_slug,
                r.Indicador,
                str(r.Unidad) if pd.notna(r.Unidad) else None,
                r.value_num,
                target_snapshot_date,
                True,
            )
            for r in df.itertuples()
        ]

        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO portfolio_companies_v2 (
                record_id, fund_name, fund_code, company_name,
                indicator_slug, indicator_name, unit, value, snapshot_date, is_latest
            ) VALUES %s
            ON CONFLICT (record_id) DO UPDATE SET
                indicator_slug = EXCLUDED.indicator_slug,
                indicator_name = EXCLUDED.indicator_name,
                unit = EXCLUDED.unit,
                value = EXCLUDED.value,
                snapshot_date = EXCLUDED.snapshot_date,
                is_latest = EXCLUDED.is_latest,
                updated_at = NOW()
            """,
            rows,
            page_size=1000
        )
        total_rows += len(rows)
        print(f"✅ portfolio_companies_v2 upserted for {fund_code}: {len(rows)} rows")

    conn.commit()
    cur.close()
    print(f"✅ portfolio_companies_v2 total rows processed: {total_rows}")


def load_company_profiles(conn):
    path = PROFILES_FILE_LOCAL if PROFILES_FILE_LOCAL.exists() else PROFILES_FILE_EC2
    if not path.exists():
        print(f"⚠️ Skipping company_profiles: file not found at {path}")
        return

    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS company_profiles (
            fund_name TEXT,
            fund_code TEXT,
            company_name TEXT,
            etapa TEXT,
            vertical TEXT,
            overview TEXT,
            created_at TIMESTAMP DEFAULT NOW(),
            updated_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (fund_code, company_name)
        );
        CREATE INDEX IF NOT EXISTS idx_company_profiles_name ON company_profiles(LOWER(company_name));
        """
    )

    df = pd.read_csv(path, encoding='latin1', encoding_errors='ignore')
    # Normalize columns
    rename_map = {
        'fondo': 'fund_name',
        'Fondo': 'fund_name',
        'company': 'company_name',
        'Company': 'company_name',
        'etapa': 'etapa',
        'Etapa': 'etapa',
        'vertical': 'vertical',
        'Vertical': 'vertical',
        'overview': 'overview',
        'Overview': 'overview',
    }
    df = df.rename(columns=rename_map)

    fund_map = {
        'nazca i': 'N1', 'nazca 1': 'N1', 'nazca fund i': 'N1', 'nazca i fund': 'N1',
        'nazca ii': 'N2', 'nazca 2': 'N2', 'nazca fund ii': 'N2', 'nazca ii fund': 'N2',
        'nazca iii': 'N3', 'nazca 3': 'N3', 'nazca fund iii': 'N3', 'nazca iii fund': 'N3',
        'bridge 1': 'BR1', 'bridge i': 'BR1'
    }

    rows = []
    skipped = 0
    for r in df.to_dict(orient='records'):
        fund_name = str(r.get('fund_name', '')).strip()
        fund_code = fund_map.get(fund_name.lower(), None) if fund_name else None
        company_name = str(r.get('company_name', '')).strip()
        etapa = r.get('etapa', None)
        vertical = r.get('vertical', None)
        overview = r.get('overview', None)
        if not fund_code or not company_name:
            skipped += 1
            continue
        rows.append((fund_name or None, fund_code, company_name, etapa, vertical, overview))

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO company_profiles (fund_name, fund_code, company_name, etapa, vertical, overview)
        VALUES %s
        ON CONFLICT (fund_code, company_name) DO UPDATE SET
            fund_name = EXCLUDED.fund_name,
            etapa = EXCLUDED.etapa,
            vertical = EXCLUDED.vertical,
            overview = EXCLUDED.overview,
            updated_at = NOW()
        """,
        rows,
        page_size=500
    )

    conn.commit()
    cur.close()
    print(f"✅ company_profiles upserted: {len(rows)} rows from {path} (skipped {skipped} invalid rows)")


def main():
    print("\n🚀 Loading v2 datasets (fund/company + catalog)")
    conn = get_conn()
    load_catalogo_indicadores(conn)
    seed_catalog_from_files(conn)
    load_fund_metrics_v2(conn)
    load_portfolio_companies_v2(conn)
    load_company_profiles(conn)
    conn.close()
    print("\n✅ All v2 loads complete (non-destructive)")


if __name__ == '__main__':
    main()
