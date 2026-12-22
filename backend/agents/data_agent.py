"""
Data Agent for Telemachus Energy Intelligence System.
Translates structured analytical query plans into deterministic, verified DuckDB SQL queries.
Includes accurate schema context, few-shot examples, and a self-correcting repair loop.
"""

import json
import sys
import re
import time
from typing import List, Dict, Any, Optional, Tuple
from pydantic import BaseModel, Field
from pathlib import Path

# Add backend to path so we can import modules
sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm, groq_chat
from config import DATA_LLM_MODEL, FAST_LLM_MODEL, LLM_MODEL, DATA_TIMEOUT_SECONDS, REFINER_TIMEOUT_SECONDS
from database import get_connection
from agents.utils import clean_json_response
from agents.schema_context import build_schema_block
from agents.timing import record_step, set_agent_total, record_tokens


class QueryResult(BaseModel):
    purpose: str = Field(description="Brief explanation of what this SQL query computes.")
    sql: str = Field(description="Executable read-only DuckDB SQL query.")


class LLMQueryPlan(BaseModel):
    queries: List[QueryResult] = Field(
        default=[],
        description="List of DuckDB SQL queries to execute."
    )
    timeline_acknowledgement: Optional[str] = Field(
        default=None,
        description="If requested dates fall outside the available dataset timeline (2011-2014) or refer to the future, provide a brief caveat. Otherwise, leave null."
    )


class DataAgentOutput(BaseModel):
    status: str = Field(description="SUCCESS, NO_DATA, or ERROR")
    queries: List[QueryResult] = []
    results: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {}
    limitations: List[str] = []
    errors: List[str] = []
    models_used: List[str] = []


DATA_AGENT_SYSTEM_PROMPT = """You are the Data Agent for the Telemachus Energy Intelligence system.

Your job is to translate a refined query plan into deterministic analytical operations over the structured energy dataset using DuckDB.

You do NOT directly converse with or answer the user.
You do NOT invent numerical values or estimate answers.
You do NOT execute updates, deletions, or schema alterations.

{schema}

STRICT SQL CONVENTIONS:
1. Always generate read-only DuckDB SQL statements (SELECT, WITH).
2. Cast date strings in `energy_data`: `CAST(day AS DATE)`.
3. For daily energy consumption, use `energy_sum` with `WHERE energy_count = 48` for full days.
4. For rankings or top/bottom requests, always add `LIMIT` (maximum 50 rows).
5. Always round aggregated float results with `ROUND(..., 3)`.
6. Provide clear, unit-descriptive column aliases (e.g. `avg_daily_kwh`, `total_consumption_kwh`, `min_temp_celsius`).
7. Quote column names containing spaces: `"Bank holidays"`.
8. TIME-SERIES GRANULARITY: When asked for trends, graphs, or consumption over a period longer than 60 days (e.g. "last 12 months", "in 2013", "over time") without explicitly asking for daily or hourly breakdown, ALWAYS aggregate by month using `strftime(CAST(day AS DATE), '%Y-%m') AS month` and `ORDER BY month ASC` (avoid returning 365+ daily rows). Only group by `day` for spans <= 60 days or when daily granularity is explicitly requested.
9. OVERLAPPING / POLYLINE / MULTI-LINE COMPARISONS: When asked for a "polyline", "multi-line", "overlapping" graph, or to compare two or more years, tariffs, or groups over the same period (e.g. "polyline graph of monthly consumption of past 3 yrs", "last year vs this year monthly", "Std vs ToU across months/hours"), return a shared x-axis column (e.g. `month` 1-12 or `slot`), a series column (e.g. `year`, `stdorToU`, `Acorn_grouped`), and the numeric metric (e.g. `avg_daily_kwh`), ordered by `year ASC, month ASC` so they plot as overlapping lines.
"""


class DataAgent:
    def __init__(self, model: str = DATA_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[DataAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model
        schema_json = json.dumps(LLMQueryPlan.model_json_schema())
        self.system_prompt = (
            DATA_AGENT_SYSTEM_PROMPT.format(schema=build_schema_block())
            + "\n\nRespond ONLY with a valid JSON object matching this schema:\n"
            + schema_json
        )

    def execute_queries(self, queries: List[QueryResult], step_prefix: str = "duckdb") -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Executes a list of queries against DuckDB.
        Returns a tuple of (combined_records, error_messages).
        """
        t_conn = time.perf_counter()
        conn = get_connection(read_only=True)
        record_step("data", f"{step_prefix}_connect", (time.perf_counter() - t_conn) * 1000)
        combined_results = []
        errors = []

        for idx, q in enumerate(queries):
            t_q = time.perf_counter()
            try:
                # Execute SQL with DuckDB (bounded to 100 rows per query for safety)
                result_df = conn.execute(q.sql).fetchdf()
                if len(result_df) > 100:
                    result_df = result_df.head(100)
                # Convert DataFrame to list of dicts for JSON serialization
                records = result_df.to_dict(orient='records')
                # Clean up any non-serializable objects (Timestamp, NaN)
                for r in records:
                    for k, v in r.items():
                        if hasattr(v, 'isoformat'):
                            r[k] = v.isoformat()
                        elif str(v) == 'nan' or (isinstance(v, float) and v != v):
                            r[k] = None
                combined_results.extend(records)
                record_step(
                    "data",
                    f"{step_prefix}_query[{idx}]",
                    (time.perf_counter() - t_q) * 1000,
                    status="ok",
                    rows=len(records),
                    purpose=q.purpose[:80],
                )
            except Exception as e:
                err_msg = f"SQL error on query '{q.purpose}': {e}"
                print(f"[DataAgent] {err_msg} | SQL: {q.sql}")
                errors.append(err_msg)
                record_step(
                    "data",
                    f"{step_prefix}_query[{idx}]",
                    (time.perf_counter() - t_q) * 1000,
                    status="error",
                    purpose=q.purpose[:80],
                    error=str(e)[:200],
                )

        t_close = time.perf_counter()
        conn.close()
        record_step("data", f"{step_prefix}_close", (time.perf_counter() - t_close) * 1000)
        return combined_results, errors

    def _repair_queries(self, failed_queries: List[QueryResult], error_messages: List[str]) -> Optional[LLMQueryPlan]:
        """
        Self-correction repair loop:
        Sends the failing SQL and DuckDB's exact error message to FAST_LLM_MODEL (flash-lite)
        to fix syntax or column errors without burning 3.8-flash quota.
        """
        if not self.client:
            return None

        print(f"[DataAgent] Initiating SQL repair on {FAST_LLM_MODEL}...")
        repair_prompt = f"""The following SQL query produced DuckDB execution errors:

ERRORS:
{chr(10).join(error_messages)}

ORIGINAL QUERIES:
{json.dumps([q.dict() for q in failed_queries], indent=2)}

Please fix the SQL queries to be fully compliant with the DuckDB schema and rules provided.
Ensure all referenced tables, columns, and joins are valid."""

        t_rep = time.perf_counter()
        try:
            text, usage = groq_chat(
                self.client,
                model=FAST_LLM_MODEL,
                system_prompt=self.system_prompt,
                user_message=repair_prompt,
                temperature=0.0,
                json_mode=True,
                timeout=REFINER_TIMEOUT_SECONDS,
            )
            record_tokens("data", usage)
            repaired_plan = LLMQueryPlan.model_validate_json(clean_json_response(text))
            record_step("data", f"sql_repair:{FAST_LLM_MODEL}", (time.perf_counter() - t_rep) * 1000, status="ok", model=FAST_LLM_MODEL, tokens=usage)
            print(f"[DataAgent] repair tokens ({FAST_LLM_MODEL}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
            print(f"[DataAgent] Successfully generated repaired SQL plan ({len(repaired_plan.queries)} queries).")
            return repaired_plan
        except Exception as e:
            record_step("data", f"sql_repair:{FAST_LLM_MODEL}", (time.perf_counter() - t_rep) * 1000, status="error", model=FAST_LLM_MODEL, error=str(e)[:200])
            print(f"[DataAgent] SQL repair loop failed: {e}")
            return None

    def _heuristic_queries(self, query: str) -> List[QueryResult]:
        q = query.lower()

        # 1. Top N households by daily consumption
        if "household" in q and ("highest" in q or "top" in q) and ("consumption" in q or "energy" in q):
            limit = 5
            match = re.search(r'(?:top|highest)\s*(\d+)', q)
            if match:
                limit = int(match.group(1))
            sql = f"""SELECT LCLid AS household_id, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh
FROM energy_data
WHERE energy_count = 48
GROUP BY LCLid
ORDER BY avg_daily_kwh DESC
LIMIT {limit};"""
            return [QueryResult(purpose=f"Top {limit} households with highest average daily consumption", sql=sql)]

        # 2. Tariff comparison (Standard vs ToU)
        elif "tariff" in q or ("standard" in q and "time of use" in q) or "tou" in q:
            sql = """SELECT stdorToU AS tariff_type, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh, COUNT(DISTINCT LCLid) AS total_households
FROM energy_data
WHERE energy_count = 48
GROUP BY stdorToU;"""
            return [QueryResult(purpose="Compare average daily consumption across Standard vs Time of Use tariffs", sql=sql)]

        # 3. Peak time / half-hour slot of the day
        elif "peak" in q and ("hour" in q or "time" in q or "slot" in q):
            sql = """SELECT slot, ROUND(AVG(kwh), 4) AS avg_slot_kwh
FROM (
    UNPIVOT (SELECT * FROM hhblock_energy LIMIT 100000)
    ON COLUMNS('^hh_')
    INTO NAME slot VALUE kwh
)
GROUP BY slot
ORDER BY avg_slot_kwh DESC
LIMIT 5;"""
            return [QueryResult(purpose="Identify peak half-hour consumption slots across households", sql=sql)]

        # 4. Coldest day in London
        elif "coldest" in q or ("lowest" in q and "temperature" in q):
            sql = """SELECT e.day, w.temperatureMin AS min_temp_celsius, ROUND(AVG(e.energy_sum), 3) AS avg_daily_kwh
FROM energy_data e
JOIN weather_daily w ON CAST(e.day AS DATE) = CAST(w.time AS DATE)
WHERE w.temperatureMin = (SELECT MIN(temperatureMin) FROM weather_daily)
  AND e.energy_count = 48
GROUP BY e.day, w.temperatureMin;"""
            return [QueryResult(purpose="Find consumption on the coldest recorded day in London", sql=sql)]

        # 5. ACORN demographic categories
        elif "acorn" in q:
            sql = """SELECT Acorn_grouped, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh, COUNT(DISTINCT LCLid) AS households_count
FROM energy_data
WHERE Acorn_grouped IS NOT NULL AND Acorn_grouped NOT IN ('ACORN-', 'ACORN-U')
  AND energy_count = 48
GROUP BY Acorn_grouped
ORDER BY avg_daily_kwh DESC;"""
            return [QueryResult(purpose="Average daily consumption grouped by ACORN category", sql=sql)]

        # 6. Specific month in 2013
        elif "month" in q and "2013" in q and ("highest" in q or "most" in q):
            sql = """SELECT strftime(CAST(day AS DATE), '%Y-%m') AS month, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh
FROM energy_data
WHERE CAST(day AS DATE) BETWEEN '2013-01-01' AND '2013-12-31'
  AND energy_count = 48
GROUP BY month
ORDER BY avg_daily_kwh DESC
LIMIT 1;"""
            return [QueryResult(purpose="Month in 2013 with highest average daily consumption", sql=sql)]

        # 7. Bank holidays
        elif "bank holiday" in q or "holiday" in q:
            sql = """SELECT 
    CASE WHEN h."Bank holidays" IS NOT NULL THEN 'Bank Holiday' ELSE 'Normal Day' END AS day_type,
    ROUND(AVG(e.energy_sum), 3) AS avg_daily_kwh,
    COUNT(DISTINCT e.day) AS days_count
FROM energy_data e
LEFT JOIN uk_bank_holidays h ON CAST(e.day AS DATE) = h."Bank holidays"
WHERE e.energy_count = 48
GROUP BY day_type;"""
            return [QueryResult(purpose="Compare consumption on UK bank holidays vs normal days", sql=sql)]

        return []

    def analyze(self, refined_query: str, data_plan: Any) -> DataAgentOutput:
        t_agent = time.perf_counter()
        if not self.client:
            try:
                self.client = get_llm()
            except Exception as e:
                # Still try heuristic queries before giving up
                t_h = time.perf_counter()
                fallback_q = self._heuristic_queries(refined_query)
                record_step("data", "heuristic_queries", (time.perf_counter() - t_h) * 1000, status="fallback")
                if fallback_q:
                    results, errors = self.execute_queries(fallback_q)
                    set_agent_total("data", (time.perf_counter() - t_agent) * 1000, models_used=["heuristic_only"])
                    return DataAgentOutput(
                        status="SUCCESS" if results else "NO_DATA",
                        queries=fallback_q,
                        results=results,
                        summary={"row_count": len(results)},
                        limitations=[],
                        errors=errors,
                        models_used=["heuristic_only"]
                    )
                set_agent_total("data", (time.perf_counter() - t_agent) * 1000, models_used=[])
                return DataAgentOutput(
                    status="NO_DATA",
                    queries=[],
                    results=[],
                    summary={},
                    limitations=[f"LLM client not configured for SQL generation: {e}"],
                    errors=[str(e)],
                    models_used=[]
                )

        user_prompt = f"Refined Query Plan to execute:\nRefined Query: {refined_query}\nData Plan: {data_plan}"

        # Groq cascade: gpt-oss-120b -> qwen3.8-27b -> gpt-oss-20b
        models_to_try = [
            self.model,
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
        ]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        llm_plan = None
        last_error = None
        models_used = []

        for m in unique_models:
            t_call = time.perf_counter()
            try:
                text, usage = groq_chat(
                    self.client,
                    model=m,
                    system_prompt=self.system_prompt,
                    user_message=user_prompt,
                    temperature=0.0,
                    json_mode=True,
                    timeout=DATA_TIMEOUT_SECONDS,
                )
                api_ms = (time.perf_counter() - t_call) * 1000
                record_tokens("data", usage)
                record_step("data", f"llm_plan:{m}", api_ms, status="ok", model=m, tokens=usage)
                print(f"[DataAgent] tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
                t_parse = time.perf_counter()
                llm_plan = LLMQueryPlan.model_validate_json(clean_json_response(text))
                record_step("data", "parse_sql_plan", (time.perf_counter() - t_parse) * 1000)
                models_used.append(m)
                break
            except Exception as e:
                api_ms = (time.perf_counter() - t_call) * 1000
                record_step("data", f"llm_plan:{m}", api_ms, status="error", model=m, error=str(e)[:200])
                last_error = e
                print(f"[DataAgent] Warning: SQL planning failed with {m} ({e})")

        if llm_plan and llm_plan.queries:
            queries_to_run = llm_plan.queries
        else:
            t_h = time.perf_counter()
            queries_to_run = self._heuristic_queries(refined_query)
            record_step("data", "heuristic_queries", (time.perf_counter() - t_h) * 1000, status="fallback", count=len(queries_to_run))
        timeline_ack = llm_plan.timeline_acknowledgement if llm_plan else None

        if queries_to_run:
            results, exec_errors = self.execute_queries(queries_to_run)

            # Self-correction repair loop: if errors occurred, attempt 1 repair using flash-lite
            if exec_errors and not results:
                repaired_plan = self._repair_queries(queries_to_run, exec_errors)
                if repaired_plan and repaired_plan.queries:
                    models_used.append(f"{FAST_LLM_MODEL} (repair)")
                    repaired_results, repaired_errors = self.execute_queries(repaired_plan.queries, step_prefix="duckdb_repair")
                    if repaired_results:
                        results = repaired_results
                        queries_to_run = repaired_plan.queries
                        exec_errors = repaired_errors

            status = "SUCCESS" if results else ("ERROR" if exec_errors else "NO_DATA")
            limitations = [timeline_ack] if timeline_ack else []
            set_agent_total("data", (time.perf_counter() - t_agent) * 1000, models_used=models_used, row_count=len(results), status=status)
            return DataAgentOutput(
                status=status,
                queries=queries_to_run,
                results=results,
                summary={"row_count": len(results)},
                limitations=limitations,
                errors=exec_errors,
                models_used=models_used
            )

        print(f"[DataAgent ERROR] All LLM models failed and no heuristic matched: {last_error}")
        set_agent_total("data", (time.perf_counter() - t_agent) * 1000, models_used=models_used, row_count=0, status="ERROR")
        return DataAgentOutput(
            status="ERROR",
            queries=[],
            results=[],
            summary={},
            limitations=["Unable to execute data analysis due to upstream rate limits."],
            errors=[str(last_error) if last_error else "No valid queries"],
            models_used=models_used
        )
