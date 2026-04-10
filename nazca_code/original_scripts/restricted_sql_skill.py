"""
Restricted SQL Skill for LP Agent
==================================

Security-hardened SQL executor that enforces:
1. Read-only operations (SELECT only)
2. Table whitelist (fund_metrics, portfolio_companies)
3. LP-scoped data filtering (automatic fund_code injection)

Author: Dan @ Nazca Ventures
Date: January 9, 2026
"""

import psycopg2
import pandas as pd
from typing import List, Dict, Optional
import re
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class SecurityError(Exception):
    """Raised when a query violates security constraints"""
    pass


class RestrictedSQLSkill:
    """
    Security-hardened SQL executor for LP Agent.
    
    Attributes:
        ALLOWED_TABLES: Whitelist of queryable tables
        FORBIDDEN_KEYWORDS: SQL operations that are blocked
    """
    
    ALLOWED_TABLES = [
        'fund_metrics', 'portfolio_companies',
        'fund_metrics_v2', 'portfolio_companies_v2',
        'fund_metrics_view', 'portfolio_companies_view',
        'catalogo_indicadores', 'company_profiles',
        # definitions / glossary
        'investopedia.terms', 'investopedia_terms', 'catalogo_indicadores_view'
    ]
    TABLES_REQUIRING_FUND_CODE = {
        'fund_metrics', 'fund_metrics_v2', 'fund_metrics_view',
        'portfolio_companies', 'portfolio_companies_v2', 'portfolio_companies_view',
        'company_profiles'
    }
    FORBIDDEN_KEYWORDS = [
        'INSERT', 'UPDATE', 'DELETE', 'DROP', 'ALTER', 
        'CREATE', 'TRUNCATE', 'GRANT', 'REVOKE'
    ]

    # Common column names to avoid misclassifying as tables
    COLUMN_NAME_EXCLUSIONS = {
        'fund_name', 'fund_code', 'company_name', 'as_of_date', 'snapshot_date',
        'nav_current', 'tvpi', 'dpi', 'rvpi', 'irr_net', 'moic',
        'current_valuation', 'ownership_percentage', 'is_active', 'value', 'unit',
        'indicator_slug', 'sector', 'stake_value', 'committed_capital',
        'entry_roi', 'blended_roi', 'pct_nav', 'pct_committed_capital',
        'invested_capital', 'vertical', 'overview', 'etapa'
    }
    
    def __init__(self, connection_string: str):
        """
        Initialize SQL skill with database connection.
        
        Args:
            connection_string: PostgreSQL connection string
                Format: "postgresql://user:password@host:port/database"
        """
        self.conn_string = connection_string
        logger.info("RestrictedSQLSkill initialized")
    
    def execute(self, query: str, lp_context: Dict) -> pd.DataFrame:
        """
        Execute SQL query with LP security context.
        
        Args:
            query: SQL SELECT statement
            lp_context: Authentication context containing:
                - lp_id: str (e.g., 'LP001')
                - accessible_funds: List[str] (e.g., ['N2', 'N3'])
        
        Returns:
            pandas DataFrame with query results
        
        Raises:
            SecurityError: If query violates security rules
            ValueError: If lp_context is invalid
        
        Example:
            >>> skill = RestrictedSQLSkill(conn_string)
            >>> context = {'lp_id': 'LP001', 'accessible_funds': ['N2', 'N3']}
            >>> df = skill.execute(
            ...     "SELECT fund_name, tvpi FROM fund_metrics WHERE is_latest = TRUE",
            ...     context
            ... )
        """
        # Normalize names, widen company matching, and rewrite to v2 tables
        query = self._normalize_fund_names(query)
        query = self._normalize_company_filters(query)
        query = self._rewrite_tables_to_v2(query)

        # Validate LP context
        self._validate_lp_context(lp_context)

        # Honor provided fund scope only
        lp_funds = sorted(set(lp_context.get('accessible_funds', [])))
        
        # Step 1: Validate query safety
        self._validate_query(query)
        
        # Step 2: Inject LP filter
        filtered_query = self._inject_lp_filter(query, lp_funds)
        
        # Step 3: Execute query
        logger.info(f"Executing query for LP {lp_context['lp_id']}: {filtered_query[:200]}...")
        
        conn = psycopg2.connect(self.conn_string)
        try:
            df = pd.read_sql(filtered_query, conn)
            logger.info(f"Query returned {len(df)} rows")
            return df
        except Exception as e:
            logger.error(f"Query execution failed: {str(e)}")
            raise
        finally:
            conn.close()

    def _normalize_fund_names(self, query: str) -> str:
        """Map common fund name variants (II/III) to canonical values present in the DB."""
        replacements = {
            # Nazca I
            r"nazca\s+i\b": "NAZCA I",
            r"nazca\s+1\b": "NAZCA I",
            r"nazca\s+fund\s+i\b": "NAZCA I",
            r"nazca\s+fund\s+1\b": "NAZCA I",
            # Nazca II
            r"nazca\s+ii\b": "NAZCA II",
            r"nazca\s+2\b": "NAZCA II",
            r"nazca\s+fund\s+ii\b": "NAZCA II",
            r"nazca\s+fund\s+2\b": "NAZCA II",
            # Nazca III
            r"nazca\s+iii\b": "NAZCA III",
            r"nazca\s+3\b": "NAZCA III",
            r"nazca\s+fund\s+iii\b": "NAZCA III",
            r"nazca\s+fund\s+3\b": "NAZCA III",
        }
        normalized = query
        for pattern, replacement in replacements.items():
            normalized = re.sub(pattern, replacement, normalized, flags=re.IGNORECASE)
        return normalized

    def _normalize_company_filters(self, query: str) -> str:
        """Make company filters case-insensitive and more forgiving (equality -> ILIKE %val%)."""
        normalized = query

        # Equality -> ILIKE %val%
        def repl_eq(match):
            col = match.group(1)
            val = match.group(2)
            return f"LOWER({col}) ILIKE LOWER('%{val}%')"

        for pat in [r"\b(company_name)\s*=\s*'([^']+)'", r"\b(name)\s*=\s*'([^']+)'"]:
            normalized = re.sub(pat, repl_eq, normalized, flags=re.IGNORECASE)

        # LIKE/ILIKE -> wrap LOWER on both sides
        def repl_like(match):
            col = match.group(1)
            op = match.group(2)
            val = match.group(3)
            return f"LOWER({col}) {op} LOWER('{val}')"

        for pat in [r"\b(company_name)\s+(ILIKE|LIKE)\s+'([^']+)'", r"\b(name)\s+(ILIKE|LIKE)\s+'([^']+)'"]:
            normalized = re.sub(pat, repl_like, normalized, flags=re.IGNORECASE)

        # IN list -> lowercase entries
        def repl_in(match):
            col = match.group(1)
            items = match.group(2)
            parts = [p.strip().strip("'") for p in items.split(',') if p.strip()]
            lowered = ", ".join([f"LOWER('%s')" % p for p in parts])
            return f"LOWER({col}) IN ({lowered})"

        for pat in [r"\b(company_name)\s+IN\s*\(([^)]+)\)", r"\b(name)\s+IN\s*\(([^)]+)\)"]:
            normalized = re.sub(pat, repl_in, normalized, flags=re.IGNORECASE)

        return normalized

    def _rewrite_tables_to_v2(self, query: str) -> str:
        """Map legacy table names to v2 views/tables without requiring DB changes."""
        mappings = {
            r"\bfund_metrics\b": "fund_metrics_view",
            r"\bportfolio_companies\b": "portfolio_companies_view",
        }
        rewritten = query
        for pattern, repl in mappings.items():
            rewritten = re.sub(pattern, repl, rewritten, flags=re.IGNORECASE)
        return rewritten
    
    def _validate_lp_context(self, lp_context: Dict):
        """Validate that LP context contains required fields"""
        required_fields = ['lp_id', 'accessible_funds']
        for field in required_fields:
            if field not in lp_context:
                raise ValueError(f"LP context missing required field: {field}")
        
        if not isinstance(lp_context['accessible_funds'], list):
            raise ValueError("accessible_funds must be a list")
        
        if len(lp_context['accessible_funds']) == 0:
            raise ValueError("accessible_funds cannot be empty")
    
    def _validate_query(self, query: str):
        """
        Check query for security violations.
        
        Raises:
            SecurityError: If query contains forbidden operations or tables
        """
        query_upper = query.upper().strip()
        
        # Check 1: Must be a SELECT
        if not query_upper.startswith('SELECT'):
            raise SecurityError("Only SELECT queries are allowed")

        # Check 1b: Disallow CTEs and FROM-less selects to prevent bypass
        if query_upper.startswith('WITH '):
            raise SecurityError("CTEs are not allowed")
        
        # Check 2: No forbidden operations
        for keyword in self.FORBIDDEN_KEYWORDS:
            if re.search(rf'\b{keyword}\b', query_upper):
                raise SecurityError(f"Forbidden operation: {keyword}")
        
        # Check 3: Table whitelist
        tables = self._extract_tables(query)
        if not tables:
            raise SecurityError("Query must reference an allowlisted table")
        for table in tables:
            if table not in self.ALLOWED_TABLES:
                raise SecurityError(f"Access denied to table: {table}")
        
        logger.info("Query passed security validation")
    
    def _inject_lp_filter(self, query: str, accessible_funds: List[str]) -> str:
        """
        Inject fund_code filter into WHERE clause to scope data to LP's funds.
        
        Args:
            query: Original SQL query
            accessible_funds: List of fund codes LP can access (e.g., ['N2', 'N3'])
        
        Returns:
            Modified query with fund_code filter
        
        Example:
            Input:  "SELECT * FROM fund_metrics"
            Output: "SELECT * FROM fund_metrics WHERE fund_code IN ('N2','N3')"
        """
        # Skip injection when no fund-scoped tables are present (definitions/terms)
        tables = self._extract_tables(query)
        fund_scoped = [t for t in tables if t in self.TABLES_REQUIRING_FUND_CODE]
        if not fund_scoped:
            logger.info("Skipping LP filter injection (no fund-scoped tables)")
            return query

        # Build filter clause
        fund_list = "','".join(accessible_funds)
        filter_clause = f"fund_code IN ('{fund_list}')"
        
        query_upper = query.upper()
        
        # Case 1: Query already has WHERE clause
        if 'WHERE' in query_upper:
            # Add to existing WHERE with AND
            where_pos = query_upper.find('WHERE')
            actual_pos = query.upper().find('WHERE')  # Get position in original case
            insert_pos = actual_pos + 5  # Position after 'WHERE'
            
            # Insert filter at beginning of WHERE clause
            modified_query = (
                query[:insert_pos] + 
                f" {filter_clause} AND " + 
                query[insert_pos:]
            )
            
        # Case 2: Query has ORDER BY but no WHERE
        elif 'ORDER BY' in query_upper:
            order_pos = query.upper().find('ORDER BY')
            modified_query = (
                query[:order_pos].rstrip() + 
                f" WHERE {filter_clause} " + 
                query[order_pos:]
            )
        
        # Case 3: Query has LIMIT but no WHERE or ORDER BY
        elif 'LIMIT' in query_upper:
            limit_pos = query.upper().find('LIMIT')
            modified_query = (
                query[:limit_pos].rstrip() + 
                f" WHERE {filter_clause} " + 
                query[limit_pos:]
            )
        
        # Case 4: Query has none of the above
        else:
            modified_query = f"{query.rstrip(';')} WHERE {filter_clause}"
        
        logger.info(f"Injected LP filter: {filter_clause}")
        return modified_query
    
    def _extract_tables(self, query: str) -> List[str]:
        """
        Extract table names from FROM and JOIN clauses.
        
        Args:
            query: SQL query string
        
        Returns:
            List of table names found in query
        """
        tables = []

        # Match FROM clause (supports schema.table)
        from_pattern = r'FROM\s+([A-Za-z0-9_\.]+)'
        from_matches = re.findall(from_pattern, query, re.IGNORECASE)
        tables.extend(from_matches)
        
        # Match JOIN clauses (supports schema.table)
        join_pattern = r'JOIN\s+([A-Za-z0-9_\.]+)'
        join_matches = re.findall(join_pattern, query, re.IGNORECASE)
        tables.extend(join_matches)

        # Normalize to lowercase and keep schema.table as-is
        normed = []
        for t in tables:
            t_l = t.lower()
            # Skip obvious column names
            if t_l in self.COLUMN_NAME_EXCLUSIONS:
                continue
            normed.append(t_l)

        return list(set(normed))  # Remove duplicates


# ============================================================================
# Convenience Functions for Common Queries
# ============================================================================

def get_fund_performance(skill: RestrictedSQLSkill, lp_context: Dict, 
                        fund_code: Optional[str] = None) -> pd.DataFrame:
    """
    Get latest fund performance metrics.
    
    Args:
        skill: RestrictedSQLSkill instance
        lp_context: LP authentication context
        fund_code: Optional specific fund (must be in accessible_funds)
    
    Returns:
        DataFrame with fund metrics
    """
    query = """
        SELECT 
            fund_name,
            fund_code,
            nav_current,
            tvpi,
            dpi,
            rvpi,
            irr_net,
            moic,
            as_of_date
        FROM fund_metrics_view
        WHERE is_latest = TRUE
    """
    
    if fund_code:
        if fund_code not in lp_context['accessible_funds']:
            raise SecurityError(f"LP does not have access to fund: {fund_code}")
        query += f" AND fund_code = '{fund_code}'"
    
    query += " ORDER BY fund_code"
    
    return skill.execute(query, lp_context)


def get_portfolio_companies(skill: RestrictedSQLSkill, lp_context: Dict,
                           limit: int = 10) -> pd.DataFrame:
    """
    Get top portfolio companies by valuation.
    
    Args:
        skill: RestrictedSQLSkill instance
        lp_context: LP authentication context
        limit: Number of companies to return
    
    Returns:
        DataFrame with portfolio companies
    """
    query = f"""
        SELECT 
            company_name,
            sector,
            current_valuation,
            moic,
            ownership_percentage,
            stake_value,
            committed_capital,
            entry_roi,
            blended_roi,
            pct_nav,
            pct_committed_capital,
            is_active
        FROM portfolio_companies_view
        WHERE is_active = TRUE
        ORDER BY current_valuation DESC
        LIMIT {limit}
    """
    
    return skill.execute(query, lp_context)


# ============================================================================
# Testing & Examples
# ============================================================================

if __name__ == "__main__":
    # Example usage (requires actual database connection)
    
    # Initialize skill
    CONNECTION_STRING = "postgresql://user:password@localhost:5432/nazca_lp_db"
    skill = RestrictedSQLSkill(CONNECTION_STRING)
    
    # Example LP context
    lp_context = {
        'lp_id': 'LP001',
        'accessible_funds': ['N2', 'N3']
    }
    
    # Test 1: Basic fund query
    print("Test 1: Fund Performance")
    print("-" * 50)
    try:
        df = get_fund_performance(skill, lp_context)
        print(df)
    except Exception as e:
        print(f"Error: {e}")
    
    # Test 2: Portfolio query
    print("\nTest 2: Portfolio Companies")
    print("-" * 50)
    try:
        df = get_portfolio_companies(skill, lp_context, limit=5)
        print(df)
    except Exception as e:
        print(f"Error: {e}")
    
    # Test 3: Security violation - forbidden table
    print("\nTest 3: Security Test (should fail)")
    print("-" * 50)
    try:
        df = skill.execute(
            "SELECT * FROM lp_access_registry",
            lp_context
        )
    except SecurityError as e:
        print(f"✓ Security check passed: {e}")
    
    # Test 4: Security violation - forbidden operation
    print("\nTest 4: Security Test (should fail)")
    print("-" * 50)
    try:
        df = skill.execute(
            "UPDATE fund_metrics SET tvpi = 3.0",
            lp_context
        )
    except SecurityError as e:
        print(f"✓ Security check passed: {e}")
