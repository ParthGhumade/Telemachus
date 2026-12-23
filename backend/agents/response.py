"""
Response Agent for Telemachus Energy Intelligence System.
Synthesizes grounded final answers merging structured DuckDB data and ChromaDB document evidence.
Adheres to strict brevity, unit labeling, and citation standards.
"""

import json
import sys
import time
from typing import Dict, Any, List, Literal, Optional
from pathlib import Path
from pydantic import BaseModel, Field

sys.path.append(str(Path(__file__).parent.parent.absolute()))
from llm import get_llm, groq_chat, groq_chat_stream
from config import RESPONSE_LLM_MODEL, FAST_LLM_MODEL, LLM_MODEL, RESPONSE_TIMEOUT_SECONDS
from agents.context_format import format_data_for_llm, format_docs_for_llm
from agents.utils import clean_json_response
from agents.timing import record_step, set_agent_total, record_tokens


class ResponseTable(BaseModel):
    headers: List[str] = Field(default_factory=list, description="Column headers with units where applicable.")
    rows: List[List[str]] = Field(default_factory=list, description="Data rows matching the header columns.")


class ChartSpec(BaseModel):
    chart_type: Literal["line", "bar", "doughnut", "pie", "scatter"] = Field(
        description="Best chart type: 'line' for time series/trends/multi-line overlaps (dates, months, hours, slots, YoY comparisons), 'bar' for rankings/comparisons, 'pie'/'doughnut' for part-to-whole shares, 'scatter' for numeric correlation."
    )
    title: str = Field(description="Concise chart title.")
    x_key: str = Field(description="Exact column name from DuckDB results to use for x-axis/labels (e.g. 'month', 'month_num', 'slot').")
    y_keys: List[str] = Field(description="One or more exact numeric column names from DuckDB results to plot (use multiple columns for wide-format multi-line charts).")
    series_key: Optional[str] = Field(
        default=None,
        description="Optional exact column name to split/pivot into separate overlapping lines/series on the same x-axis (e.g. 'year', 'tariff_type', 'stdorToU', 'Acorn_grouped') when rows are in long format."
    )
    x_label: Optional[str] = Field(default=None, description="Human-readable x-axis label.")
    y_label: Optional[str] = Field(default=None, description="Human-readable y-axis label with units.")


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
    chart: Optional[ChartSpec] = Field(
        default=None,
        description="Include whenever the user asks for a graph/chart/plot/trend OR when DuckDB returns >= 3 plottable rows (e.g. monthly trends, rankings, group comparisons). Leave null for docs-only or single-value answers."
    )
    citations: List[str] = Field(
        default_factory=list,
        description="Relevant source filenames (with page if available) actually used to support the answer."
    )


def _to_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return None


def build_chart_payload(
    spec: Optional[ChartSpec],
    data_rows: Optional[List[Dict[str, Any]]],
    original_query: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Deterministically hydrates a Chart.js-ready payload from real DuckDB rows
    using the LLM's ChartSpec (chart type + column selection). Falls back to
    auto-detecting columns if the user explicitly asked for a chart/graph.
    """
    if not data_rows or len(data_rows) < 2:
        return None

    rows = data_rows[:50]
    all_keys = list(rows[0].keys())
    key_map = {k.lower(): k for k in all_keys}

    numeric_keys = [
        k for k in all_keys
        if sum(1 for r in rows if _to_float(r.get(k)) is not None) >= max(2, len(rows) // 2)
    ]
    if not numeric_keys:
        return None

    q_lower = (original_query or "").lower()
    explicit_chart_ask = any(
        w in q_lower for w in ("graph", "chart", "plot", "visual", "trend", "bar ", "line ", "pie ", "scatter", "histogram")
    )

    if spec is None:
        if not explicit_chart_ask:
            return None
        non_num_keys = [k for k in all_keys if k not in numeric_keys]
        x_key = non_num_keys[0] if non_num_keys else all_keys[0]
        y_keys = [k for k in numeric_keys if k != x_key][:3] or [numeric_keys[0]]
        is_time = any(t in x_key.lower() for t in ("month", "day", "date", "time", "year", "hour", "slot", "hh_"))
        chart_type = "line" if is_time else "bar"
        title = f"{y_keys[0].replace('_', ' ').title()} by {x_key.replace('_', ' ').title()}"
        x_label, y_label = x_key.replace("_", " ").title(), y_keys[0].replace("_", " ").title()
    else:
        chart_type = spec.chart_type
        x_key = key_map.get((spec.x_key or "").lower())
        if not x_key:
            non_num = [k for k in all_keys if k not in numeric_keys]
            x_key = non_num[0] if non_num else all_keys[0]
        resolved_y = [key_map[y.lower()] for y in (spec.y_keys or []) if y and y.lower() in key_map]
        resolved_y = [y for y in resolved_y if y in numeric_keys]
        y_keys = resolved_y[:3] if resolved_y else ([k for k in numeric_keys if k != x_key][:1] or [numeric_keys[0]])
        title = (spec.title or "").strip() or f"{y_keys[0].replace('_', ' ').title()} by {x_key.replace('_', ' ').title()}"
        x_label = spec.x_label or x_key.replace("_", " ").title()
        y_label = spec.y_label or y_keys[0].replace("_", " ").title()

    if chart_type == "scatter" and len(numeric_keys) >= 2:
        x_num = x_key if x_key in numeric_keys else numeric_keys[0]
        y_num = y_keys[0] if y_keys[0] != x_num else [k for k in numeric_keys if k != x_num][0]
        points = []
        for r in rows:
            xv, yv = _to_float(r.get(x_num)), _to_float(r.get(y_num))
            if xv is not None and yv is not None:
                points.append({"x": xv, "y": yv})
        if len(points) < 2:
            return None
        return {
            "type": "scatter",
            "title": title,
            "x_label": x_label,
            "y_label": y_label,
            "labels": [],
            "datasets": [{"label": y_label, "data": points}],
        }

    series_key = key_map.get((spec.series_key or "").lower()) if spec and spec.series_key else None
    if series_key and series_key == x_key:
        series_key = None

    # Auto-detect long-format series column when x_key repeats (e.g. month + year + avg_daily_kwh)
    if not series_key and chart_type in ("line", "bar"):
        raw_x_vals = [str(r.get(x_key, "")) for r in rows]
        if len(raw_x_vals) > len(set(raw_x_vals)):
            candidates = [k for k in all_keys if k != x_key and k not in y_keys]
            for c in candidates:
                distinct = {str(r.get(c, "")) for r in rows}
                if 2 <= len(distinct) <= 6:
                    series_key = c
                    break

    if series_key and y_keys:
        from collections import OrderedDict
        y_col = y_keys[0]
        # Preserve encounter order (or sort numeric/sortable x keys naturally)
        x_order = list(OrderedDict.fromkeys(str(r.get(x_key, "")) for r in rows))
        try:
            x_order = sorted(x_order, key=lambda v: float(v))
        except ValueError:
            pass
        series_map: Dict[str, Dict[str, Optional[float]]] = OrderedDict()
        for r in rows:
            s_val = str(r.get(series_key, ""))
            x_val = str(r.get(x_key, ""))
            series_map.setdefault(s_val, {})[x_val] = _to_float(r.get(y_col))
        datasets = [
            {"label": s_name, "data": [pts.get(xl) for xl in x_order]}
            for s_name, pts in series_map.items()
        ]
        if datasets and len(datasets) >= 2:
            return {
                "type": chart_type,
                "title": title,
                "x_label": x_label,
                "y_label": y_label,
                "labels": x_order,
                "datasets": datasets,
            }

    labels = [str(r.get(x_key, "")) for r in rows]
    datasets = []
    for yk in y_keys:
        vals = [_to_float(r.get(yk)) for r in rows]
        if any(v is not None for v in vals):
            datasets.append({
                "label": yk.replace("_", " "),
                "data": vals,
            })
    if not datasets:
        return None

    # Auto-rollup daily ISO series (> 31 points) into monthly buckets so charts stay readable
    if (
        len(labels) > 31
        and all(len(l) >= 10 and l[4:5] == "-" and l[7:8] == "-" for l in labels)
    ):
        from collections import OrderedDict
        months = OrderedDict()
        for idx, lbl in enumerate(labels):
            ym = lbl[:7]
            months.setdefault(ym, []).append(idx)
        if len(months) >= 2:
            rolled_labels = list(months.keys())
            rolled_datasets = []
            for ds in datasets:
                use_sum = any(w in ds["label"].lower() for w in ("total", "sum", "count"))
                rolled_vals = []
                for idxs in months.values():
                    pts = [ds["data"][i] for i in idxs if ds["data"][i] is not None]
                    if not pts:
                        rolled_vals.append(None)
                    elif use_sum:
                        rolled_vals.append(round(sum(pts), 3))
                    else:
                        rolled_vals.append(round(sum(pts) / len(pts), 3))
                rolled_datasets.append({"label": ds["label"], "data": rolled_vals})
            labels, datasets = rolled_labels, rolled_datasets
            if x_label and x_label.lower() in ("date", "day"):
                x_label = "Month"

    # Auto-split YYYY-MM series spanning multiple years into overlapping yearly lines
    # when the user asks for a polyline / multi-line / overlapping / YoY comparison
    wants_polyline = any(
        w in q_lower for w in ("polyline", "multi-line", "multiline", "multi line", "overlap", "yoy", "year over year", "compare")
    )
    if (
        wants_polyline
        and chart_type == "line"
        and len(datasets) == 1
        and len(labels) > 12
        and all(len(l) >= 7 and l[4:5] == "-" and l[:4].isdigit() and l[5:7].isdigit() for l in labels)
    ):
        from collections import OrderedDict
        years_map: Dict[str, Dict[str, Optional[float]]] = OrderedDict()
        for idx, lbl in enumerate(labels):
            yr, mo = lbl[:4], str(int(lbl[5:7]))
            years_map.setdefault(yr, {})[mo] = datasets[0]["data"][idx]
        if len(years_map) >= 2:
            months_axis = [str(m) for m in range(1, 13)]
            return {
                "type": "line",
                "title": title,
                "x_label": "Month",
                "y_label": y_label,
                "labels": months_axis,
                "datasets": [
                    {"label": yr, "data": [pts.get(m) for m in months_axis]}
                    for yr, pts in years_map.items()
                ],
            }

    return {
        "type": chart_type,
        "title": title,
        "x_label": x_label,
        "y_label": y_label,
        "labels": labels,
        "datasets": datasets,
    }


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
6. `chart`: Whenever the user asks for a graph/chart/plot/trend OR when DuckDB returns >= 3 plottable rows, populate `chart` using exact column names from the DuckDB data (`line` for time/month/day/slot series, `bar` for rankings/comparisons, `pie`/`doughnut` for shares, `scatter` for correlations). For overlapping multi-line comparisons (e.g. comparing years, tariffs, or ACORN groups over months/hours), set `series_key` to the grouping column (e.g. `year`, `tariff_type`, `stdorToU`) if rows are long-format, OR pass multiple numeric columns in `y_keys` if wide-format.
7. `citations`: Include only document filenames (and page if shown) that actually support your answer. Ignore irrelevant excerpts.
8. Grounding & brevity: Every number must come from the provided context. Keep text concise (under 200-250 words unless detailed breakdown is requested). If DATA STATUS is NO_DATA or ERROR, explain clearly without exposing stack traces.
"""


RESPONSE_AGENT_STREAM_PROMPT = """You are the Response Agent for the Telemachus Energy Intelligence system.

Write a direct, grounded, concise Markdown answer using ONLY the provided DATA and DOCUMENT EVIDENCE.

RULES:
1. Start immediately with 1-2 decisive sentences answering the question with exact numbers and units. No filler.
2. Address every sub-question and comparison clearly. If two sources/domains are independent, state that explicitly.
3. For out-of-scope questions, state clearly that the requested data does not exist and explain what the dataset actually tracks.
4. Keep prose concise (under 180 words). Do NOT draw a Markdown table or write an Assumptions line — the backend appends both deterministically.
5. Cite relevant document filenames inline as `[filename]` when using doc evidence; ignore irrelevant excerpts.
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
                   limitations: List[str],
                   return_chart: bool = False):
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
                        chart_payload = build_chart_payload(sr.chart, raw_rows, original_query=original_query)
                        record_step("response", f"llm_call:{m}", api_ms, status="ok", model=m, tokens=usage, has_chart=bool(chart_payload))
                        print(f"[ResponseAgent] tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
                        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used=m)
                        return (rendered, chart_payload) if return_chart else rendered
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
            fb_text = "\n".join(response_parts)
            fb_chart = build_chart_payload(None, results, original_query=original_query)
            return (fb_text, fb_chart) if return_chart else fb_text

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
            fb_text = "\n".join(response_parts)
            return (fb_text, None) if return_chart else fb_text

        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used="fallback_empty")
        if limitations:
            msg = f"I could not retrieve records for your query due to dataset boundaries: {'; '.join(limitations)}"
            return (msg, None) if return_chart else msg
        msg = "I could not find relevant documentation or dataset records answering your query."
        return (msg, None) if return_chart else msg

    def synthesize_stream(
        self,
        original_query: str,
        refined_query: str,
        assumptions: List[str],
        doc_evidence: Dict[str, Any],
        data_results: Dict[str, Any],
        limitations: List[str],
    ):
        """
        Streams ResponseAgent prose tokens in real time from Groq while keeping
        table, chart, and assumptions 100% deterministic.
        Yields tuples: ("meta", {"chart": ...}), ("token", str), ("end", full_text).
        """
        t_agent = time.perf_counter()
        t_fmt = time.perf_counter()
        formatted_data = format_data_for_llm(data_results)
        formatted_docs = format_docs_for_llm(doc_evidence)
        record_step("response", "context_format", (time.perf_counter() - t_fmt) * 1000)

        raw_rows = data_results.get("results", []) if data_results else []
        chart_payload = build_chart_payload(None, raw_rows, original_query=original_query)
        yield ("meta", {"chart": chart_payload})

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

Provide the concise grounded answer now."""

        models_to_try = [self.model, "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        prose_parts: List[str] = []
        used_model = "fallback"

        if self.client:
            for m in unique_models:
                t_call = time.perf_counter()
                emitted_any = False
                try:
                    usage = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "total_tokens": 0}
                    for kind, payload in groq_chat_stream(
                        self.client,
                        model=m,
                        system_prompt=RESPONSE_AGENT_STREAM_PROMPT,
                        user_message=user_prompt,
                        temperature=0.1,
                        timeout=RESPONSE_TIMEOUT_SECONDS,
                    ):
                        if kind == "token":
                            emitted_any = True
                            prose_parts.append(payload)
                            yield ("token", payload)
                        elif kind == "done":
                            usage = payload
                    if emitted_any:
                        api_ms = (time.perf_counter() - t_call) * 1000
                        record_tokens("response", usage)
                        record_step("response", f"llm_stream:{m}", api_ms, status="ok", model=m, tokens=usage, has_chart=bool(chart_payload))
                        print(f"[ResponseAgent] stream tokens ({m}): in={usage['input_tokens']} out={usage['output_tokens']} think={usage['thinking_tokens']} total={usage['total_tokens']}")
                        used_model = m
                        break
                except Exception as e:
                    api_ms = (time.perf_counter() - t_call) * 1000
                    record_step("response", f"llm_stream:{m}", api_ms, status="error", model=m, error=str(e)[:200])
                    print(f"[ResponseAgent] Stream warning with {m}: {e}")
                    if emitted_any:
                        used_model = m
                        break

        if not prose_parts:
            fallback_text, _ = self.synthesize(
                original_query=original_query,
                refined_query=refined_query,
                assumptions=[],
                doc_evidence=doc_evidence,
                data_results=data_results,
                limitations=limitations,
                return_chart=True,
            )
            prose_parts.append(fallback_text)
            yield ("token", fallback_text)

        # Deterministic trailing Markdown table (>= 2 rows) + real Refiner assumptions
        footer_parts: List[str] = []
        if raw_rows and len(raw_rows) >= 2:
            headers = [str(k) for k in raw_rows[0].keys()]
            table_lines = [
                "| " + " | ".join(headers) + " |",
                "| " + " | ".join(["---"] * len(headers)) + " |",
            ]
            for r in raw_rows[:25]:
                table_lines.append("| " + " | ".join(str(r.get(k, "")) for k in headers) + " |")
            footer_parts.append("\n".join(table_lines))

        clean_assumptions = [a.strip() for a in (assumptions or []) if a and a.strip()]
        if clean_assumptions:
            footer_parts.append(f"*Assumptions: {'; '.join(clean_assumptions)}*")

        footer = ("\n\n" + "\n\n".join(footer_parts)) if footer_parts else ""
        if footer:
            yield ("token", footer)

        full_text = ("".join(prose_parts).strip() + footer).strip()
        set_agent_total("response", (time.perf_counter() - t_agent) * 1000, model_used=used_model)
        yield ("end", full_text)
