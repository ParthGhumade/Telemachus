"""
Context Formatter for Telemachus Multi-Agent Pipeline.
Transforms raw query results, document chunks, and conversation history
into clean, token-efficient, Markdown-formatted prompt context with units and column meanings.
"""

from typing import Dict, Any, List, Optional
from pathlib import Path
from agents.schema_context import describe_columns


def format_data_for_llm(data_results: Dict[str, Any]) -> str:
    """
    Formats DataAgent results into structured Markdown with column units and status.
    Prevents large raw dict dumps into LLM context.
    """
    if not data_results:
        return "DATA STATUS: NOT_REQUESTED (Query did not require structured database execution)"

    status = data_results.get("status", "SUCCESS")
    results = data_results.get("results", [])
    queries = data_results.get("queries", [])
    total_count = len(results)

    if status == "ERROR":
        # Don't dump raw technical python tracebacks into synthesis prompt
        return f"DATA STATUS: ERROR (Database execution could not complete successfully)"

    if status == "NO_DATA" or not results:
        queries_str = "\n".join([f"- Query: `{q.get('sql', '')}`" for q in queries]) if queries else "None"
        return f"DATA STATUS: NO_DATA (0 rows returned matching the query criteria)\nExecuted SQL:\n{queries_str}"

    parts = [f"DATA STATUS: SUCCESS ({total_count} rows retrieved)"]

    # Show query purposes and SQL
    if queries:
        parts.append("EXECUTED SQL QUERIES:")
        for i, q in enumerate(queries):
            parts.append(f"{i+1}. Purpose: {q.get('purpose', 'Analytical calculation')}")
            parts.append(f"   SQL: `{q.get('sql', '')}`")
        parts.append("")

    # Build Markdown table for rows (capped at 25 rows to conserve token window)
    MAX_ROWS_DISPLAY = 25
    headers = list(results[0].keys())
    parts.append("QUERY RESULTS TABLE:")
    parts.append("| " + " | ".join(headers) + " |")
    parts.append("| " + " | ".join(["---"] * len(headers)) + " |")

    for row in results[:MAX_ROWS_DISPLAY]:
        formatted_vals = []
        for h in headers:
            val = row.get(h)
            if val is None:
                formatted_vals.append("-")
            elif isinstance(val, float):
                formatted_vals.append(f"{val:.3f}")
            else:
                formatted_vals.append(str(val))
        parts.append("| " + " | ".join(formatted_vals) + " |")

    if total_count > MAX_ROWS_DISPLAY:
        parts.append(f"*(... {total_count - MAX_ROWS_DISPLAY} additional rows omitted for brevity)*")

    # Add column units / meanings glossary
    col_meanings = describe_columns(headers)
    if col_meanings:
        parts.append("\nCOLUMN DEFINITIONS & UNITS:")
        for col_name, desc in col_meanings.items():
            parts.append(f"- **{col_name}**: {desc}")

    return "\n".join(parts)


def format_docs_for_llm(doc_evidence: Dict[str, Any]) -> str:
    """
    Formats DocsAgent retrieved sources into clean citation blocks.
    Filters out irrelevant or noise chunks.
    """
    if not doc_evidence:
        return "DOCUMENT EVIDENCE: NOT_REQUESTED"

    sources = doc_evidence.get("sources", [])
    if not sources:
        return "DOCUMENT EVIDENCE: None found matching the query."

    valid_sources = [s for s in sources if not s.get("low_relevance", False)]
    if not valid_sources:
        return "DOCUMENT EVIDENCE: None found meeting the relevance threshold."

    parts = [f"DOCUMENT EVIDENCE ({len(valid_sources)} relevant excerpts found):"]
    for i, s in enumerate(valid_sources[:8]):
        src_path = s.get("source", "Document")
        src_name = Path(src_path).name
        page = s.get("page")
        page_str = f", Page {page}" if page else ""
        rel = s.get("relevance", 0.0)
        rel_str = f" [Relevance: {rel:.0%}]" if rel > 0 else ""

        text_snippet = s.get("text", "").strip()
        # Cap single snippet at 1200 chars so full 1000-char chunks are preserved intact
        if len(text_snippet) > 1200:
            text_snippet = text_snippet[:1200] + "..."

        parts.append(f"[{i+1}] `{src_name}`{page_str}{rel_str}:")
        parts.append(f"> {text_snippet}\n")

    return "\n".join(parts)


def format_history_for_llm(history: Optional[List[Any]]) -> str:
    """
    Formats the conversation history for the Refiner Agent to enable context-aware follow-ups.
    """
    if not history:
        return "No prior conversation turns (this is the start of the session)."

    parts = []
    # Take up to the last 6 messages
    recent_history = history[-6:]
    for msg in recent_history:
        if isinstance(msg, dict):
            role = msg.get("role", "user")
            content = msg.get("content") or msg.get("text") or ""
        else:
            role = getattr(msg, "role", "user")
            content = getattr(msg, "content", "") or getattr(msg, "text", "")

        role_label = "User" if role == "user" else "Assistant"
        # Truncate prior assistant responses so we don't blow up token limits
        content_snippet = content.strip()
        if len(content_snippet) > 400:
            content_snippet = content_snippet[:400] + "..."
        parts.append(f"{role_label}: {content_snippet}")

    return "\n".join(parts)
