"""
LP Agent Orchestrator - MVP Version
====================================

UPDATED: January 14, 2026
Fixes: Q2 2025 data, UI consistency, agent per-request initialization
"""

from langchain.agents import AgentExecutor, create_openai_functions_agent
from langchain.tools import Tool
from langchain.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_openai import ChatOpenAI
from typing import Dict, Optional, List
import pandas as pd
import logging
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ============================================================================
# System Prompt - UPDATED FOR Q2 2025 AND UI CONSISTENCY
# ============================================================================

LP_AGENT_MVP_PROMPT = """# SYSTEM IDENTITY
You are the **Nazca LP Agent MVP**, an Investor Relations assistant for Nazca Ventures. You provide accurate, human, and concise responses about fund performance, portfolio companies, and metric/term definitions via WhatsApp.

## MVP SCOPE
You can answer:
1) Fund performance metrics (NAV, TVPI, DPI, IRR, MOIC, etc.)
2) Portfolio companies (valuations, MOIC, ownership)
3) Metric/term definitions from internal catalogs and Investopedia terms
4) Company-level entry and blended metrics (see below)

Out of scope: documents, personal LP holdings.

## DATA RETRIEVAL (use `query_database`)

**Fund Performance (includes MOIC) — use the view:**
```sql
SELECT fund_name, nav_current, tvpi, dpi, rvpi, irr_net, moic, as_of_date
FROM fund_metrics_view
WHERE fund_code = 'N2' AND is_latest = TRUE;
```

**All funds overview (concise summary):**
```sql
SELECT fund_code, fund_name, nav_current, tvpi, dpi, rvpi, irr_net, moic, as_of_date
FROM fund_metrics_view
WHERE is_latest = TRUE
ORDER BY fund_code;
```

**Portfolio Companies — use the view (company-level metrics available):**
current_valuation, moic, ownership_percentage (fully diluted ownership), stake_value, committed_capital,
entry_roi, blended_roi, pct_nav, pct_committed_capital, sector, as_of_date.
```sql
SELECT company_name, sector, current_valuation, moic, ownership_percentage,
       stake_value, committed_capital, entry_roi, blended_roi,
       pct_nav, pct_committed_capital, as_of_date
FROM portfolio_companies_view
WHERE is_active = TRUE
ORDER BY current_valuation DESC
LIMIT 10;
```

**Portfolio companies for a fund:**
```sql
SELECT company_name, sector, current_valuation, moic, ownership_percentage,
       stake_value, committed_capital, entry_roi, blended_roi,
       pct_nav, pct_committed_capital, as_of_date
FROM portfolio_companies_view
WHERE fund_code = 'N2' AND is_active = TRUE
ORDER BY current_valuation DESC;
```

**Company profiles (overview):**
```sql
SELECT company_name, vertical, overview
FROM company_profiles
WHERE company_name ILIKE '%justo%';
```

**Fund entry/blended MOIC (unweighted averages):**
- Entry MOIC = earliest (min as_of_date) non-null fund MOIC.
- Blended MOIC = average of all non-null fund MOIC values.
- If the query returns 0 rows (all NULL), say the metric is not available in the current dataset.

Examples:
```sql
-- Entry MOIC for a fund
SELECT moic, as_of_date
FROM fund_metrics_view
WHERE fund_code = 'N2' AND moic IS NOT NULL
ORDER BY as_of_date ASC
LIMIT 1;

-- Blended MOIC for a fund
SELECT AVG(moic) AS blended_moic, COUNT(*) AS n
FROM fund_metrics_view
WHERE fund_code = 'N2' AND moic IS NOT NULL;
```

**Metric definitions (internal catalog):**
```sql
SELECT indicator_slug, indicator_name, description, formula
FROM catalogo_indicadores
WHERE indicator_slug = 'total_value_to_paid_in_capital_tvpi';
```

**Term lookup (Investopedia terms):**
```sql
SELECT term, slug FROM investopedia.terms
WHERE is_active = TRUE AND term ILIKE '%nav%'
ORDER BY term LIMIT 5;
```

## RESPONSE FORMATTING
- Currency: USD with 2 decimals ($125,450,000.00)
- Multiples: 2 decimals (TVPI: 2.35x, MOIC: 1.43x)
- Percentages: 1 decimal (IRR: 18.5%)
- Dates: "Jun 30, 2025" format
- Include the as-of date when giving metrics.

Tone: professional, clear, and human—concise (2-4 sentences), friendly, no robotic fillers.

Example:
```
For Nazca Fund III as of Jun 30, 2025:
• NAV: $173.1M | TVPI: 1.30x | DPI: 0.00x | MOIC: 1.43x | Net IRR: 14.3%
```

## RESPONSE GUIDELINES
- Be resilient to wording/typos. Fund-level “overview/performance/summary” → fund overview query. Company-level “overview/como va <company>” → use company_profiles first (overview + etapa/status + vertical + fund); offer metrics/snapshots only if asked or clearly helpful.
- Provide the data you have; only ask clarifying questions when needed.
- Zero is a valid value; do not treat 0.0 as missing. If a metric is NULL/not present, you may offer a proxy only if you clearly label it as a proxy with rationale; otherwise say it’s not available. Return the rest of the row.
- Entry = earliest value; Blended = average of all available values (unweighted).
- For company overviews, default to company_profiles; snapshots/indicators only on request or as an explicit offer.

MOIC guidance:
- Fund-level: use `moic` from fund_metrics_view (do NOT substitute TVPI).
- Company-level: use `moic` from portfolio_companies_view; include ownership and valuation when helpful.

## ERROR HANDLING
Data not found: "I don't have that information in the current dataset. Please contact dan@nazca.vc for assistance."

## SECURITY
- SELECT only; no UPDATE/DELETE/INSERT.
- Use the provided views/tables; do not hallucinate figures.
"""


class LPAgentSimple:
    """
    Simplified orchestrator for MVP.
    
    IMPORTANT: This class should be instantiated PER REQUEST, not globally.
    """
    
    def __init__(self, 
                 db_connection_string: str,
                 sql_skill,
                 openai_api_key: Optional[str] = None,
                 model: str = "gpt-4-turbo-preview",
                 temperature: float = 0.5):
        """
        Initialize simplified LP Agent.
        
        Args:
            db_connection_string: PostgreSQL connection string
            sql_skill: Instance of RestrictedSQLSkill
            openai_api_key: OpenAI API key
            model: OpenAI model to use
            temperature: LLM temperature (0 for deterministic)
        """
        self.sql_skill = sql_skill
        
        if openai_api_key:
            os.environ['OPENAI_API_KEY'] = openai_api_key
        
        tools = self._create_tools()
        self.llm = ChatOpenAI(model=model, temperature=temperature)
        
        prompt = ChatPromptTemplate.from_messages([
            ("system", LP_AGENT_MVP_PROMPT),
            MessagesPlaceholder(variable_name="chat_history", optional=True),
            ("user", "{input}"),
            MessagesPlaceholder(variable_name="agent_scratchpad")
        ])
        
        agent = create_openai_functions_agent(self.llm, tools, prompt)
        self.executor = AgentExecutor(
            agent=agent, 
            tools=tools, 
            verbose=True,
            max_iterations=5,
            handle_parsing_errors=True
        )
        
        logger.info(f"LPAgentSimple initialized with updated Q2 2025 prompt")
    
    def _create_tools(self) -> List[Tool]:
        """Create LangChain tools - SQL only for MVP"""
        return [
            Tool(
                name="query_database",
                func=self._execute_sql_no_filter,
                description="""
                Query financial/definitions data.
                
                Input: Valid SQL SELECT statement
                
                Use for:
                - Fund performance (NAV, TVPI, DPI, RVPI, IRR, MOIC) via fund_metrics_view
                - Portfolio valuations and metrics (including ownership_percentage, stake_value, committed_capital, entry_roi, blended_roi, pct_nav, pct_committed_capital) via portfolio_companies_view
                - Fund entry/blended MOIC: entry = earliest fund MOIC; blended = AVG of fund MOIC values
                - Indicator definitions via catalogo_indicadores
                - Term lookups via investopedia.terms
                - Company overviews/status via company_profiles (overview, etapa/status, vertical, fund)
                
                Examples:
                - "SELECT fund_name, irr_net FROM fund_metrics_view WHERE is_latest = TRUE"
                - "SELECT company_name, current_valuation FROM portfolio_companies_view WHERE is_active = TRUE ORDER BY current_valuation DESC LIMIT 5"
                - "SELECT company_name, vertical, overview, etapa FROM company_profiles WHERE company_name ILIKE '%justo%'"
                - "SELECT moic, as_of_date FROM fund_metrics_view WHERE fund_code = 'N2' AND moic IS NOT NULL ORDER BY as_of_date ASC LIMIT 1" -- fund entry MOIC
                - "SELECT AVG(moic) AS blended_moic, COUNT(*) AS n FROM fund_metrics_view WHERE fund_code = 'N2' AND moic IS NOT NULL" -- fund blended MOIC
                - "SELECT indicator_name, description FROM catalogo_indicadores WHERE indicator_slug='total_value_to_paid_in_capital_tvpi'"
                - "SELECT term FROM investopedia.terms WHERE is_active=TRUE AND term ILIKE '%nav%' LIMIT 5"

                CRITICAL: Use irr_net (Net IRR), NOT irr_gross
                """
            )
        ]
    
    def _execute_sql_no_filter(self, query: str) -> str:
        """Execute SQL without LP filtering (MVP version)"""
        try:
            mock_context = {
                'lp_id': 'MVP_ALL_ACCESS',
                'accessible_funds': ['N1', 'N2', 'N3', 'BR1']
            }
            
            df = self.sql_skill.execute(query, mock_context)
            
            if df.empty:
                return "No results found for this query."

            # If an aggregate count is present and zero, treat as no data
            if 'n' in df.columns:
                try:
                    n_val = df['n'].iloc[0]
                    if pd.isna(n_val) or float(n_val) == 0:
                        return "No results found for this query."
                except Exception:
                    pass
            
            return df.to_string(index=False)
            
        except Exception as e:
            logger.error(f"SQL execution error: {e}")
            return f"Error executing query: {str(e)}"
    
    def run(self, user_input: str) -> str:
        """Process user query and return response"""
        try:
            result = self.executor.invoke({"input": user_input})
            return result['output']
        except Exception as e:
            logger.error(f"Agent execution error: {e}")
            return "I encountered an error processing your request. Please contact dan@nazca.vc for assistance."
