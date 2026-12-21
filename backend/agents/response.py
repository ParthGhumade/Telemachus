"""
Response Agent for Telemachus Energy Intelligence System.
Synthesizes grounded final answers merging structured DuckDB data and ChromaDB document evidence.
Adheres to strict brevity, unit labeling, and citation standards.
"""

import sys
import time
from typing import Dict, Any, List, Optional
from pathlib import Path
from pydantic import BaseModel

sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm, groq_chat
from config import RESPONSE_LLM_MODEL, FAST_LLM_MODEL, LLM_MODEL
from agents.context_format import format_data_for_llm, format_docs_for_llm
from agents.timing import record_step, set_agent_total, record_tokens

RESPONSE_AGENT_SYSTEM_PROMPT = """You are the Response Agent for the Telemachus Energy Intelligence system.

Your job is to produce a direct, grounded, and concise answer to the user's question using ONLY the provided DATA and DOCUMENT EVIDENCE.

CRITICAL FORMATTING & SYNTHESIS RULES:
1. DECISIVE LEAD:
   - Begin immediately with 1-2 sentences directly answering the question with specific numbers and explicit units (e.g., "10.0 mV/°C", "101.336 kWh/day", "-5.64 °C").
   - Do NOT start with conversational filler (e.g., "Based on the comprehensive dataset analysis...", "Sure! Here is the data you requested...").

2. MULTI-PART QUESTIONS & COMPARISONS:
   - Address EACH sub-question or component requested by the user thoroughly.
   - If asked to compare two entities or mechanisms from different sources (e.g. LM35 sensor electrical specs vs water heater thermostat reduction; or London Smart Meter dataset vs Energy Conserving Chair project):
     * Present the facts for BOTH entities clearly and accurately based on their respective sources.
     * Explicitly state whether a factual relationship exists. If they are independent/unrelated mechanisms (e.g., one is a sensor hardware spec and the other is a residential habit; or the smart meter dataset has no connection to the chair project), state that clearly rather than fabricating a connection or substituting unrelated measures.

3. DISTRACTOR & OUT-OF-SCOPE QUESTIONS:
   - If the user asks about an entity, metric, or geographical breakdown that does not exist in the data or documents (e.g., London borough-level energy conserving chair savings):
     * Explicitly state that no such data exists in the provided sources.
     * Clarify what the dataset actually tracks (e.g., household LCLid and ACORN socio-economic groups, not London boroughs or chair installations).
     * Never hallucinate names, numbers, or substitute alternative interventions as if they answered the question.

4. TECHNICAL DETAILS & LISTS:
   - When asked to name components or list items (e.g., all components in a circuit, or three specific ways energy is wasted):
     * Provide the complete, exhaustive list as documented in the source evidence.
     * Explain operational roles (e.g. 555 timer IC configured as a monostable multivibrator providing a time delay before cutting power to fan/light) clearly and concisely.

5. STRUCTURED PRESENTATION:
   - For rankings, comparisons, or more than 3 data points, use a clean Markdown table or concise bulleted list.
   - For document-backed questions, summarize key takeaways in bullet points or concise paragraphs.

6. CITATIONS & GROUNDING:
   - Cite document evidence inline using `[filename]` or `[filename, Page X]`.
   - If retrieved document excerpts are NOT relevant to the specific user question, IGNORE THEM. Never cite irrelevant text.
   - NEVER invent or calculate new numerical values from memory. Every number must originate from the provided context.

7. EXPLICIT ASSUMPTIONS:
   - If technical assumptions were made by the Refiner, include exactly ONE italicized line at the end:
     *Assumptions: [concise list of assumptions used]*
   - Do NOT create entire paragraphs or unnecessary headings explaining the obvious.

8. BREVITY & TONE:
   - Keep answers clear and professional, typically under 200-250 words unless the user explicitly requested detailed breakdown.
   - If DATA STATUS is NO_DATA or ERROR, explain clearly what was not found without exposing internal Python traces or API error payloads.
"""


class ResponseAgent:
    def __init__(self, model: str = RESPONSE_LLM_MODEL):
        try:
            self.client = get_llm()
        except Exception as e:
            self.client = None
            print(f"[ResponseAgent] Note: LLM client not configured ({e}). Running in resilient fallback mode.")
        self.model = model
        self.system_prompt = RESPONSE_AGENT_SYSTEM_PROMPT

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
                        json_mode=False,
                    )
                    api_ms = (time.perf_counter() - t_call) * 1000
                    record_tokens("response", usage)
                    if text and text.strip():
                        record_step("response", f"llm_call:{m}", api_ms, status="ok", model=m, tokens=usage)
                        print(f"[ResponseAgent] tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
                        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used=m)
                        return text.strip()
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
