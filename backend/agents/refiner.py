"""
Refiner Agent for Telemachus Energy Intelligence System.
Transforms user natural-language queries (and conversation history) into precise,
unambiguous structured query plans for downstream Data and Docs agents.
Eliminates clarifying questions in favor of deterministic standard defaults and explicit assumptions.
"""

import json
import time
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

import sys
from pathlib import Path

# Add backend to path so we can import llm
sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm, groq_chat
from config import REFINER_LLM_MODEL, FAST_LLM_MODEL, LLM_MODEL, REFINER_TIMEOUT_SECONDS
from agents.utils import clean_json_response
from agents.schema_context import build_catalog_block
from agents.context_format import format_history_for_llm
from agents.timing import record_step, set_agent_total, record_tokens


class DataPlan(BaseModel):
    metrics: List[str] = Field(
        default=[],
        description="Dataset metrics needed (e.g. 'energy_sum', 'energy_mean', 'temperatureMin', 'hh_*')."
    )
    filters: List[str] = Field(
        default=[],
        description="Filter conditions (e.g. 'energy_count = 48', 'stdorToU = ToU', 'Acorn_grouped = Affluent')."
    )
    group_by: List[str] = Field(
        default=[],
        description="Attributes to group by (e.g. 'LCLid', 'stdorToU', 'Acorn_grouped', 'day')."
    )
    operations: List[str] = Field(
        default=[],
        description="Mathematical aggregations (e.g. 'AVG', 'SUM', 'COUNT', 'RANK', 'MIN', 'MAX')."
    )
    time_range: Optional[str] = Field(
        default=None,
        description="Target timeframe (historical range: 2011-11-23 to 2014-02-28)."
    )


class DocPlan(BaseModel):
    search_queries: List[str] = Field(
        default=[],
        description="Semantic search queries to look up in the vector index of energy whitepapers/guides."
    )


class RefinerOutput(BaseModel):
    status: str = Field(
        default="READY",
        description="Always 'READY'. Clarification questions are disabled in favor of assumptions."
    )
    original_query: str = Field(description="The original user query as entered.")
    refined_query: str = Field(
        description="A clear, self-contained formulation of the query with pronouns and follow-up context resolved."
    )
    intent: str = Field(description="Core analytical or informational objective.")
    assumptions: List[str] = Field(
        default=[],
        description="Explicit technical assumptions adopted (e.g. 'Assuming daily consumption refers to energy_sum with energy_count = 48 for complete days')."
    )
    requires_data: bool = Field(
        default=False,
        description="True if quantitative dataset calculations (DuckDB) are needed."
    )
    requires_docs: bool = Field(
        default=False,
        description="True if unstructured whitepapers, guides, or definitions (ChromaDB) are needed."
    )
    data_plan: Optional[DataPlan] = Field(
        default=None,
        description="Structured database execution plan when requires_data is True."
    )
    doc_plan: Optional[DocPlan] = Field(
        default=None,
        description="Semantic document retrieval plan when requires_docs is True."
    )


REFINER_SYSTEM_PROMPT = """You are the Query Refiner Agent for the Telemachus Energy Intelligence system.

Your job is to transform a user's natural language question into a structured, unambiguous execution plan for downstream agents (DataAgent and DocsAgent).

{catalog}

CORE OPERATIONAL RULES:
1. NEVER ASK CLARIFYING QUESTIONS:
   - Do NOT ask the user to clarify terms like "high", "low", "peak", "consumption", or "recent".
   - Instead, adopt the standard industry default definitions below and state them explicitly in `assumptions`.
   - Your output status must ALWAYS be "READY".

2. STANDARD DEFAULT DEFINITIONS:
   - "consumption" / "daily consumption" -> Use `energy_sum` (total daily kWh), filtered to `energy_count = 48` (complete 48 half-hour days).
   - "peak hours" / "peak time of day" -> The half-hour slot (`hhblock_energy`) with the highest average consumption across households.
   - "highest" / "top" -> Rank descending and limit to top 5 unless a specific count is requested.
   - "recent" -> The final 3 months of available data (December 2013 to February 2014).
   - Unspecified timeframes -> Default to the full dataset timeline (2011-11-23 to 2014-02-28).
   - Time-series / graphs spanning > 60 days (e.g. "last 12 months", "in 2013", "over time") without explicit daily/hourly request -> Set `group_by: ["month"]` (monthly aggregation), NOT `["day"]`.
   - Future dates (e.g. 2025 forecast) -> Mark as historical data limitation in assumptions; dataset concludes Feb 2014.

3. MULTI-PART & MULTI-TOPIC DECOMPOSITION:
   - When a query asks about two distinct topics or compares two mechanisms (e.g. LM35 sensor vs water heaters; energy waste in homes vs chair circuit; smart meter consumption vs chair approach):
     * In `doc_plan.search_queries`, generate separate, targeted queries for EACH concept (e.g. `["LM35 sensor output per degree Celsius", "water heater temperature setting reduction saves energy"]`). Do NOT lump multiple topics into a single search string.
   - If the query asks for numerical data from the smart meter dataset AND document-based context or hardware details, set BOTH `requires_data = True` and `requires_docs = True`.

4. ROUTING CRITERIA:
   - `requires_data`: Questions involving numbers, statistics, household rankings, tariff comparisons, weather metrics, or trends.
   - `requires_docs`: Questions involving whitepapers, guides, hardware specifications, circuit components, energy saving tips, or background context.
   - Both can be True if the query asks for both numbers and explanations.

5. CONVERSATIONAL CONTEXT & FOLLOW-UP RESOLUTION:
   - Inspect the provided prior conversation history.
   - If the user asks a follow-up query (e.g. "what about ToU?", "which of those used more on weekends?"), synthesize previous context into a fully self-contained `refined_query` that does not depend on pronouns or elliptical phrasing.
"""


class RefinerAgent:
    def __init__(self, model: str = REFINER_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[RefinerAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model
        schema_json = json.dumps(RefinerOutput.model_json_schema())
        self.system_prompt = (
            REFINER_SYSTEM_PROMPT.format(catalog=build_catalog_block())
            + "\n\nRespond ONLY with a valid JSON object matching this schema:\n"
            + schema_json
        )

    def _heuristic_refine(self, query: str, history: Optional[List[Any]] = None) -> RefinerOutput:
        q_lower = query.lower()
        data_keywords = [
            "household", "mac0", "highest", "lowest", "kwh", "tariff", "tou", "standard",
            "2012", "2013", "2014", "average", "median", "sum", "consumption", "weather",
            "coldest", "temperature", "acorn", "bank holiday", "month", "peak hour", "borough"
        ]
        doc_keywords = [
            "report", "whitepaper", "guide", "what are", "why", "how", "efficiency",
            "conservation", "recommend", "explain", "benefit", "outlier",
            "chair", "circuit", "lm35", "555", "timer", "sensor", "heater", "component",
            "waste", "wasted", "saving"
        ]

        # Check if follow-up references earlier topics
        refined = query
        if history and len(history) > 0 and ("those" in q_lower or "it" in q_lower or "what about" in q_lower):
            last_user_turn = ""
            for msg in reversed(history):
                role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", "")
                text = msg.get("content") or msg.get("text") if isinstance(msg, dict) else (getattr(msg, "content", "") or getattr(msg, "text", ""))
                if role == "user":
                    last_user_turn = text
                    break
            if last_user_turn:
                refined = f"{last_user_turn} -> In addition: {query}"

        requires_data = any(k in q_lower for k in data_keywords) or any(k in refined.lower() for k in data_keywords)
        requires_docs = any(k in q_lower for k in doc_keywords) or not requires_data

        assumptions = [
            "Using energy_sum (kWh) for daily totals with complete 48-reading days",
            "Covering available dataset timeline (2011-2014)"
        ]

        data_plan = None
        if requires_data:
            data_plan = DataPlan(
                metrics=["energy_sum"],
                filters=["energy_count = 48"],
                operations=["AVG"]
            )

        doc_plan = None
        if requires_docs:
            queries = []
            if "lm35" in q_lower and ("water" in q_lower or "heater" in q_lower):
                queries = [
                    "LM35 sensor output per degree Celsius",
                    "water heater temperature setting reduction saves energy"
                ]
            elif "chair" in q_lower and ("waste" in q_lower or "wasted" in q_lower):
                queries = [
                    "ways electrical energy is wasted in homes",
                    "energy conserving chair circuit operation light fan"
                ]
            elif "chair" in q_lower and ("555" in q_lower or "component" in q_lower):
                queries = [
                    "components used in energy conserving chair circuit",
                    "role of 555 timer IC in time delay circuit"
                ]
            elif "chair" in q_lower:
                queries = ["energy conserving chair circuit"]
            else:
                queries = [query]
            doc_plan = DocPlan(search_queries=queries)

        return RefinerOutput(
            status="READY",
            original_query=query,
            refined_query=refined,
            intent="energy_intelligence_analysis",
            assumptions=assumptions,
            requires_data=requires_data,
            requires_docs=requires_docs,
            data_plan=data_plan,
            doc_plan=doc_plan
        )

    def refine(self, query: str, history: Optional[List[Any]] = None) -> RefinerOutput:
        t_agent = time.perf_counter()
        if not self.client:
            t0 = time.perf_counter()
            out = self._heuristic_refine(query, history)
            record_step("refiner", "heuristic_fallback", (time.perf_counter() - t0) * 1000, status="fallback")
            set_agent_total("refiner", (time.perf_counter() - t_agent) * 1000, model_used="heuristic_only")
            return out

        t0 = time.perf_counter()
        history_context = format_history_for_llm(history)
        record_step("refiner", "history_format", (time.perf_counter() - t0) * 1000)
        user_message = f"PRIOR CONVERSATION HISTORY:\n{history_context}\n\nCURRENT USER QUERY:\n{query}"

        models_to_try = [self.model, "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        for m in unique_models:
            t_call = time.perf_counter()
            try:
                text, usage = groq_chat(
                    self.client,
                    model=m,
                    system_prompt=self.system_prompt,
                    user_message=user_message,
                    temperature=0.1,
                    json_mode=True,
                    timeout=REFINER_TIMEOUT_SECONDS,
                )
                api_ms = (time.perf_counter() - t_call) * 1000
                record_tokens("refiner", usage)
                record_step("refiner", f"llm_call:{m}", api_ms, status="ok", model=m, tokens=usage)
                print(f"[RefinerAgent] tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")

                t_parse = time.perf_counter()
                output = RefinerOutput.model_validate_json(clean_json_response(text))
                output.status = "READY"  # Guarantee READY status
                record_step("refiner", "parse_json", (time.perf_counter() - t_parse) * 1000)
                set_agent_total("refiner", (time.perf_counter() - t_agent) * 1000, model_used=m)
                return output
            except Exception as e:
                api_ms = (time.perf_counter() - t_call) * 1000
                record_step("refiner", f"llm_call:{m}", api_ms, status="error", model=m, error=str(e)[:200])
                print(f"[RefinerAgent] Warning: LLM refinement failed with {m} ({e})")

        print("[RefinerAgent] Falling back to direct intent routing heuristic.")
        t_fb = time.perf_counter()
        out = self._heuristic_refine(query, history)
        record_step("refiner", "heuristic_fallback", (time.perf_counter() - t_fb) * 1000, status="fallback")
        set_agent_total("refiner", (time.perf_counter() - t_agent) * 1000, model_used="heuristic_fallback")
        return out
