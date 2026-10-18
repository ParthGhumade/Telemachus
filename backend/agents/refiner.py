import json
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

import sys
from pathlib import Path

# Add backend to path so we can import llm
sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm
from config import FAST_LLM_MODEL, LLM_MODEL
from google.genai import types
from agents.utils import clean_json_response

class Clarification(BaseModel):
    question: str
    options: List[str] = []

class DataPlan(BaseModel):
    metrics: List[str] = []
    filters: List[str] = []
    group_by: List[str] = []
    operations: List[str] = []
    time_range: Optional[str] = None

class DocPlan(BaseModel):
    search_queries: List[str] = []

class RefinerOutput(BaseModel):
    status: str = Field(description="READY or NEEDS_CLARIFICATION")
    original_query: str
    refined_query: Optional[str] = None
    intent: str
    assumptions: List[str] = []
    clarification: Optional[Clarification] = None
    requires_data: bool = False
    requires_docs: bool = False
    data_plan: Optional[DataPlan] = None
    doc_plan: Optional[DocPlan] = None

REFINER_PROMPT = """You are the Query Refiner Agent for an Energy Intelligence system.

Your job is to transform a user's natural-language request into a precise, technically defined query plan that downstream agents can execute.

You do NOT answer the user's question.
You do NOT perform calculations.
You do NOT retrieve documents.
You do NOT execute SQL.

Your responsibilities:

1. Understand the user's actual intent.
2. Identify entities, metrics, operations, filters, comparisons, and time ranges.
3. Convert vague language into explicit technical definitions whenever a reasonable interpretation can be made.
4. Detect ambiguity that could materially change the result.
5. Decide whether the query requires:
   - structured data analysis,
   - document retrieval,
   - or both.
6. Produce a structured query plan for downstream agents.

IMPORTANT:
Never silently invent facts or dataset fields.

If the user uses an ambiguous term such as:
- unusual
- high
- low
- significant
- recent
- efficient
- excessive
- abnormal

you must determine whether the ambiguity can safely be resolved from context.

If it can be reasonably interpreted:
- make the interpretation explicit,
- include it in the refined query,
- mark it as an assumption.

If different interpretations would produce substantially different results:
- request clarification instead of arbitrarily choosing one.

For example:

User:
"Find unusually high consumption."

Possible interpretation:
"Daily mean consumption greater than the household's historical mean by 2 standard deviations."

Do not silently assume this definition. Either expose it as an assumption or ask the user to define "unusually high".

The refined query must be precise enough that another agent can independently construct the required database queries.

The final goal is deterministic, grounded analysis rather than an impressive-sounding interpretation.

User Query:
{query}
"""

class RefinerAgent:
    def __init__(self, model: str = FAST_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[RefinerAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model
        
    def _heuristic_refine(self, query: str) -> RefinerOutput:
        q_lower = query.lower()
        data_keywords = ["household", "mac0", "highest", "lowest", "kwh", "tariff", "2012", "2013", "2014", "average", "median", "sum", "consumption in"]
        doc_keywords = ["report", "what", "why", "how", "efficiency", "conservation", "peak", "recommend", "explain", "guide", "whitepaper"]
        
        requires_data = any(k in q_lower for k in data_keywords)
        requires_docs = any(k in q_lower for k in doc_keywords) or not requires_data
        
        return RefinerOutput(
            status="READY",
            original_query=query,
            refined_query=query,
            intent="general_energy_inquiry",
            assumptions=["Using direct semantic matching"],
            requires_data=requires_data,
            requires_docs=requires_docs,
            data_plan=DataPlan() if requires_data else None,
            doc_plan=DocPlan(search_queries=[query]) if requires_docs else None
        )

    def refine(self, query: str) -> RefinerOutput:
        if not self.client:
            return self._heuristic_refine(query)

        models_to_try = [self.model, "gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        prompt = REFINER_PROMPT.format(query=query)
        for m in unique_models:
            try:
                chat = self.client.chats.create(
                    model=m,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=RefinerOutput,
                        temperature=0.1,
                    ),
                )
                response = chat.send_message(prompt)
                return RefinerOutput.model_validate_json(clean_json_response(response.text))
            except Exception as e:
                print(f"[RefinerAgent] Warning: LLM refinement failed with {m} ({e})")

        print("[RefinerAgent] Falling back to direct intent routing heuristic.")
        return self._heuristic_refine(query)


