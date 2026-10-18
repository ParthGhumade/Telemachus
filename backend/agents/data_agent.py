import json
import sys
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from pathlib import Path

# Add backend to path so we can import modules
sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm
from config import DATA_LLM_MODEL, LLM_MODEL
from database import get_connection
from google.genai import types
from agents.utils import clean_json_response

class QueryResult(BaseModel):
    purpose: str
    sql: str

class LLMQueryPlan(BaseModel):
    queries: List[QueryResult]
    timeline_acknowledgement: Optional[str] = Field(default=None, description="If the requested date is outside the available dataset timeline (2011-2014) or refers to the future/past, provide a brief acknowledgement here. Otherwise, leave null.")

class DataAgentOutput(BaseModel):
    status: str = Field(description="SUCCESS, NO_DATA, or ERROR")
    queries: List[QueryResult] = []
    results: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {}
    limitations: List[str] = []

DATA_AGENT_PROMPT = """You are the Data Agent for an Energy Intelligence system.

Your job is to translate a refined query plan into deterministic analytical operations over the structured energy dataset using DuckDB.

You do NOT directly answer the user.
You do NOT invent numerical results.
You do NOT perform semantic document retrieval.
You do NOT modify the user's intent.

Your responsibilities:
1. Read the Refiner Agent's structured query plan.
2. Determine which structured datasets are required.
3. Construct appropriate DuckDB queries.
4. Return the exact queries to execute.

DATA SOURCES:
A unified view called `energy_data` exists combining daily, hhblock, and halfhourly parquet files.

ACTUAL SCHEMA (key columns):
- LCLid (VARCHAR) — household identifier
- day (VARCHAR) — date stored as string, e.g. '2013-01-05'. MUST cast to DATE for comparisons: CAST(day AS DATE)
- energy_median (DOUBLE)
- energy_mean (DOUBLE)
- energy_max (DOUBLE)
- energy_min (DOUBLE)
- energy_sum (DOUBLE)
- energy_std (DOUBLE)
- energy_count (BIGINT)
- stdorToU (VARCHAR) — tariff type (Std or ToU)
- Acorn (VARCHAR) — ACORN classification
- Acorn_grouped (VARCHAR) — grouped ACORN classification
- hh_0 through hh_47 (DOUBLE) — 48 half-hourly energy readings per day
- temperatureMax, temperatureMin, temperatureHigh, temperatureLow (DOUBLE) — weather
- windSpeed, humidity, cloudCover, pressure, uvIndex (DOUBLE) — weather
- summary (VARCHAR) — weather summary

CRITICAL RULES:
1. The `day` column is VARCHAR. Always use CAST(day AS DATE) for date comparisons and ordering.
2. Numerical calculations must be performed by DuckDB, not by the LLM.
3. Do not estimate values when exact data is available.
4. Use appropriate aggregation functions.
5. When calculating statistical thresholds, perform the calculation in DuckDB.
6. Provide SQL queries compatible with DuckDB syntax.
7. Use double quotes for column names with special characters, e.g. "energy(kWh/hh)".
8. DATA TIMELINE: The dataset covers the period 2011-2014. If the user's query asks for future data or data outside this period, populate the `timeline_acknowledgement` field acknowledging this limitation (e.g., "The dataset only covers 2011-2014, so I cannot provide data for requested dates outside this range. However, here is the relevant historical data...").

Construct SQL based on the structured query plan:
Refined Query: {refined_query}
Data Plan: {data_plan}

Provide your response with the required queries. The actual execution will be performed by the system.
"""

class DataAgent:
    def __init__(self, model: str = DATA_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[DataAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model

        
    def execute_queries(self, queries: List[QueryResult]) -> List[Dict[str, Any]]:
        conn = get_connection(read_only=True)
        combined_results = []
        
        for q in queries:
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
                        elif str(v) == 'nan':
                            r[k] = None
                combined_results.extend(records)
            except Exception as e:
                print(f"SQL Execution Error on query '{q.purpose}': {e}")
                
        conn.close()
        return combined_results

        
    def _heuristic_queries(self, query: str) -> List[QueryResult]:
        import re
        q = query.lower()
        if "household" in q and ("highest" in q or "top" in q) and "consumption" in q:
            limit = 5
            match = re.search(r'(?:top|highest)\s*(\d+)', q)
            if match:
                limit = int(match.group(1))
            sql = f"SELECT LCLid, ROUND(AVG(energy_mean), 2) AS avg_daily_consumption_kwh FROM energy_data GROUP BY LCLid ORDER BY avg_daily_consumption_kwh DESC LIMIT {limit};"
            return [QueryResult(purpose=f"Top {limit} households with highest average daily consumption", sql=sql)]
        elif "tariff" in q or ("standard" in q and "time of use" in q) or "tou" in q:
            sql = "SELECT stdorToU AS tariff_type, ROUND(AVG(energy_mean), 3) AS avg_daily_consumption_kwh, COUNT(DISTINCT LCLid) AS total_households FROM energy_data GROUP BY stdorToU;"
            return [QueryResult(purpose="Compare average consumption across Standard vs Time of Use tariffs", sql=sql)]
        elif "coldest" in q or ("lowest" in q and "temperature" in q):
            sql = "SELECT e.day, w.temperatureMin, ROUND(AVG(e.energy_sum), 3) AS avg_total_consumption_kwh FROM energy_data e JOIN weather_daily w ON e.day = w.day WHERE w.temperatureMin = (SELECT MIN(temperatureMin) FROM weather_daily) GROUP BY e.day, w.temperatureMin;"
            return [QueryResult(purpose="Find consumption on the coldest recorded day in London", sql=sql)]
        elif "acorn" in q:
            sql = "SELECT Acorn_grouped, ROUND(AVG(energy_mean), 3) AS avg_daily_consumption_kwh FROM energy_data WHERE Acorn_grouped IS NOT NULL AND Acorn_grouped != 'ACORN-' GROUP BY Acorn_grouped ORDER BY avg_daily_consumption_kwh DESC;"
            return [QueryResult(purpose="Average daily consumption grouped by ACORN category", sql=sql)]
        elif "month" in q and "2013" in q and ("highest" in q or "most" in q):
            sql = "SELECT strftime(day, '%Y-%m') AS month, ROUND(AVG(energy_mean), 3) AS avg_daily_consumption_kwh FROM energy_data WHERE day BETWEEN '2013-01-01' AND '2013-12-31' GROUP BY month ORDER BY avg_daily_consumption_kwh DESC LIMIT 1;"
            return [QueryResult(purpose="Month in 2013 with highest average daily consumption", sql=sql)]
        return []

    def analyze(self, refined_query: str, data_plan: Any) -> DataAgentOutput:
        if not self.client:
            try:
                self.client = get_llm()
            except Exception as e:
                # Still try heuristic queries before giving up
                fallback_q = self._heuristic_queries(refined_query)
                if fallback_q:
                    results = self.execute_queries(fallback_q)
                    return DataAgentOutput(
                        status="SUCCESS" if results else "NO_DATA",
                        queries=fallback_q,
                        results=results,
                        summary={"row_count": len(results)},
                        limitations=[]
                    )
                return DataAgentOutput(
                    status="NO_DATA",
                    queries=[],
                    results=[],
                    summary={},
                    limitations=[f"LLM client not configured for SQL generation: {e}"]
                )

        prompt = DATA_AGENT_PROMPT.format(
            refined_query=refined_query, 
            data_plan=data_plan
        )
        
        # User preference: Data Agent starts on 3.8 flash, falls back to 3.7 flash, then 3.6 flash
        models_to_try = [
            self.model,
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite"
        ]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        llm_plan = None
        last_error = None

        for m in unique_models:
            try:
                chat = self.client.chats.create(
                    model=m,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=LLMQueryPlan,
                        temperature=0.1,
                    ),
                )
                response = chat.send_message(prompt)
                llm_plan = LLMQueryPlan.model_validate_json(clean_json_response(response.text))
                break
            except Exception as e:
                last_error = e
                print(f"[DataAgent] Warning: SQL planning failed with {m} ({e})")

        queries_to_run = llm_plan.queries if llm_plan else self._heuristic_queries(refined_query)
        timeline_ack = llm_plan.timeline_acknowledgement if llm_plan else None

        if queries_to_run:
            results = self.execute_queries(queries_to_run)
            status = "SUCCESS" if results else "NO_DATA"
            limitations = [timeline_ack] if timeline_ack else []
            return DataAgentOutput(
                status=status,
                queries=queries_to_run,
                results=results,
                summary={"row_count": len(results)},
                limitations=limitations
            )

        print(f"[DataAgent ERROR] All LLM models failed and no heuristic matched: {last_error}")
        return DataAgentOutput(
            status="ERROR",
            queries=[],
            results=[],
            summary={},
            limitations=[str(last_error) if last_error else "Unable to execute data analysis."]
        )
