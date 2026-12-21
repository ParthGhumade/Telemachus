"""
Response Agent for Telemachus Energy Intelligence System.
Synthesizes grounded final answers merging structured DuckDB data and ChromaDB document evidence.
Adheres to strict brevity, unit labeling, and citation standards.
"""

import json
import sys
import time
from typing import Dict, Any, List, Optional
from pathlib import Path
from pydantic import BaseModel, Field

sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm, groq_chat
from config import RESPONSE_LLM_MODEL, FAST_LLM_MODEL, LLM_MODEL, RESPONSE_TIMEOUT_SECONDS
from agents.context_format import format_data_for_llm, format_docs_for_llm
from agents.utils import clean_json_response
from agents.timing import record_step, set_agent_total, record_tokens


class ResponseTable(BaseModel):
    headers: List[str] = Field(default_factory=list, description="Column headers with units where applicable.")
    rows: List[List[str]] = Field(default_factory=list, description="Data rows matching the header columns.")


class StructuredResponse(BaseModel):
    lead: str = Field(description="Direct 1-2 sentence answer with specific numbers and explicit units. No filler.")
    key_points: List[str] = Field(
        default_factory=list,
        description="Optional concise bullet points. Do NOT duplicate rows already shown in the table."
    )
    table: Optional[ResponseTable] = Field(
        default=None,
        description="Structured table for rankings, comparisons, or more than 3 data points. Leave null if not needed."
    )
    citations: List[str] = Field(
        default_factory=list,
        description="Relevant source filenames (with page if available) actually used to support the answer."
    )


def render_structured_response(
    sr: StructuredResponse,
    assumptions: List[str],
    data_rows: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Deterministically renders StructuredResponse + Refiner assumptions to clean Markdown.
    If the LLM omitted a table when DuckDB returned >= 2 rows, builds the table directly
    from the DuckDB rows so tabular results are always shown reliably.
    """
    parts: List[str] = []
    if sr.lead and sr.lead.strip():
        parts.append(sr.lead.strip())

    table_headers: List[str] = []
    table_rows: List[List[str]] = []
    if sr.table and sr.table.headers and sr.table.rows:
        table_headers = [str(h).strip() for h in sr.table.headers]
        table_rows = [[str(c).strip() for c in row] for row in sr.table.rows]
    elif data_rows and len(data_rows) >= 2:
        table_headers = [str(k) for k in data_rows[0].keys()]
        table_rows = [[str(r.get(k, "")) for k in data_rows[0].keys()] for r in data_rows[:25]]

    if table_headers and table_rows:
        table_lines = [
            "| " + " | ".join(table_headers) + " |",
            "| " + " | ".join(["---"] * len(table_headers)) + " |",
        ]
        for row in table_rows:
            padded = row[: len(table_headers)]
            while len(padded) < len(table_headers):
                padded.append("")
            table_lines.append("| " + " | ".join(padded) + " |")
        parts.append("\n".join(table_lines))

    # Avoid duplicating rows in bullets when a deterministic table was rendered
    if not (sr.table and sr.table.headers and sr.table.rows) and table_headers and table_rows:
        points = []
    else:
        points = [p.strip() for p in (sr.key_points or []) if p and p.strip()]
    if points:
        parts.append("\n".join(f"- {p}" for p in points))

    cites = [c.strip() for c in (sr.citations or []) if c and c.strip()]
    if cites:
        parts.append("**Sources:** " + ", ".join(f"`{c}`" for c in cites))

    clean_assumptions = [a.strip() for a in (assumptions or []) if a and a.strip()]
    if clean_assumptions:
        parts.append(f"*Assumptions: {'; '.join(clean_assumptions)}*")

    return "\n\n".join(parts)


RESPONSE_AGENT_SYSTEM_PROMPT = """You are the Response Agent for the Telemachus Energy Intelligence system.

Produce a direct, grounded, and concise JSON answer using ONLY the provided DATA and DOCUMENT EVIDENCE.

RULES:
1. `lead`: Begin immediately with 1-2 sentences directly answering the question with specific numbers and explicit units. No conversational filler.
2. Multi-part & comparisons: Address every sub-question. If comparing independent domains (e.g. smart meter data vs hardware circuit), state facts for both and clarify whether a link exists.
3. Out-of-scope / distractor questions: Explicitly state when requested data does not exist and clarify what the dataset actually tracks. Never fabricate numbers or substitute unrelated metrics.
4. `table`: Use for rankings, comparisons, or more than 3 data points. Put column units in headers. Do NOT repeat table rows in `key_points`.
5. `key_points`: Use for concise bulleted takeaways, exhaustive documented component lists, or document-backed facts.
6. `citations`: Include only document filenames (and page if shown) that actually support your answer. Ignore irrelevant excerpts.
7. Grounding & brevity: Every number must come from the provided context. Keep text concise (under 200-250 words unless detailed breakdown is requested). If DATA STATUS is NO_DATA or ERROR, explain clearly without exposing stack traces.
"""


class ResponseAgent:
    def __init__(self, model: str = RESPONSE_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[ResponseAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model
        schema_json = json.dumps(StructuredResponse.model_json_schema())
        self.system_prompt = (
            RESPONSE_AGENT_SYSTEM_PROMPT
            + "\nRespond ONLY with a valid JSON object matching this schema:\n"
            + schema_json
        )

    def synthesize(self, 
                   original_query: str, 
                   refined_query: str, 
                   assumptions: List[str], 
                   doc_evidence: Dict[str, Any], 
                   data_results: Dict[str, Any],
                   limitations: List[str]) -> str:
        t_agent = time.perf_counter()
        
        # Build structured context using context_format
        t_fmt = time.perf_counter()
        formatted_data = format_data_for_llm(data_results)
        formatted_docs = format_docs_for_llm(doc_evidence)
        record_step("response", "context_format", (time.perf_counter() - t_fmt) * 1000)
        assumptions_str = "; ".join(assumptions) if assumptions else "None"
        limitations_str = "; ".join(limitations) if limitations else "None"

        user_prompt = f"""USER QUERY: {original_query}
REFINED INTERPRETATION: {refined_query}
ASSUMPTIONS: {assumptions_str}
LIMITATIONS / CAVEATS: {limitations_str}

=== STRUCTURED DATA FROM DUCKDB ===
{formatted_data}

=== RETRIEVED DOCUMENT EVIDENCE ===
{formatted_docs}

Please produce the final grounded answer following the formatting guidelines."""

        models_to_try = [self.model, "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        if self.client:
            for m in unique_models:
                t_call = time.perf_counter()
                try:
                    text, usage = groq_chat(
                        self.client,
                        model=m,
                        system_prompt=self.system_prompt,
                        user_message=user_prompt,
                        temperature=0.1,
                        json_mode=True,
                        timeout=RESPONSE_TIMEOUT_SECONDS,
                    )
                    api_ms = (time.perf_counter() - t_call) * 1000
                    record_tokens("response", usage)
                    if text and text.strip():
                        sr = StructuredResponse.model_validate_json(clean_json_response(text))
                        raw_rows = data_results.get("results", []) if data_results else []
                        rendered = render_structured_response(sr, assumptions, data_rows=raw_rows)
                        record_step("response", f"llm_call:{m}", api_ms, status="ok", model=m, tokens=usage)
                        print(f"[ResponseAgent] tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
                        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used=m)
                        return rendered
                    record_step("response", f"llm_call:{m}", api_ms, status="empty", model=m, tokens=usage)
                except Exception as e:
                    api_ms = (time.perf_counter() - t_call) * 1000
                    record_step("response", f"llm_call:{m}", api_ms, status="error", model=m, error=str(e)[:200])
                    print(f"[ResponseAgent] Warning during LLM generation with {m}: {e}")

        # Grounded fallback synthesis directly from analytical dataset results
        t_fb = time.perf_counter()
        results = data_results.get("results", []) if data_results else []
        if results:
            response_parts = [
                "### Analytical Data Results\n",
                "Based on the smart meter dataset records for your query:\n"
            ]
            headers = list(results[0].keys())
            response_parts.append("| " + " | ".join(headers) + " |")
            response_parts.append("| " + " | ".join(["---"] * len(headers)) + " |")
            for row in results[:15]:
                response_parts.append("| " + " | ".join(str(row.get(h, '')) for h in headers) + " |")
            if assumptions:
                response_parts.append(f"\n*Assumptions: {'; '.join(assumptions)}*")
            record_step("response", "fallback_format", (time.perf_counter() - t_fb) * 1000, status="fallback")
            set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used="fallback_data")
            return "\n".join(response_parts)

        # Grounded fallback synthesis directly from retrieved RAG evidence
        sources = doc_evidence.get("sources", []) if doc_evidence else []
        valid_sources = [s for s in sources if not s.get("low_relevance", False)]
        if valid_sources:
            response_parts = [
                "### Evidence from Retrieved Documents\n",
                "Based on indexed reference documentation:\n"
            ]
            for i, src in enumerate(valid_sources[:3]):
                source_name = Path(src.get('source', 'document')).name
                page_info = f" (Page {src.get('page')})" if src.get('page') else ""
                relevance_info = f" [Relevance: {src.get('relevance', 0):.0%}]"
                response_parts.append(f"**{i+1}. `{source_name}`{page_info}{relevance_info}:**\n> {src.get('text', '').strip()}\n")
            record_step("response", "fallback_format", (time.perf_counter() - t_fb) * 1000, status="fallback")
            set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used="fallback_docs")
            return "\n".join(response_parts)

        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used="fallback_empty")
        if limitations:
            return f"I could not retrieve records for your query due to dataset boundaries: {'; '.join(limitations)}"
        return "I could not find relevant documentation or dataset records answering your query."
