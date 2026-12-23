import sys
import time
import logging
from pathlib import Path
import json

# Add current dir to path to import local modules
sys.path.append(str(Path(__file__).parent.absolute()))

from agents.refiner import RefinerAgent
from agents.data_agent import DataAgent
from agents.response import ResponseAgent
from agents.timing import start_timing, end_timing, bind_recorder, record_step, set_agent_total
from inputpdf import DocsAgent

timing_logger = logging.getLogger("telemachus.timing")

class Orchestrator:
    def __init__(self):
        print("Initializing Agents...")
        self.refiner = RefinerAgent()
        self.data_agent = DataAgent()
        self.response_agent = ResponseAgent()
        
        # Try initializing DocsAgent, if chroma_db doesn't exist it might output an error
        try:
            self.docs_agent = DocsAgent()
        except Exception as e:
            print(f"Warning: DocsAgent failed to initialize (Ensure chroma_db exists): {e}")
            self.docs_agent = None

    def _generate_followups(self, query: str, refiner_output, data_results) -> list:
        q = query.lower()
        if "peak" in q or "hour" in q:
            return [
                "Which 5 households had the highest daily consumption?",
                "What is the average consumption for Standard vs Time of Use tariffs?",
                "How does weather correlate with peak energy usage?"
            ]
        elif "household" in q or "highest" in q or "tariff" in q:
            return [
                "What was the average energy consumption on the coldest day in London?",
                "How does consumption vary across ACORN socio-economic groups?",
                "What are the top recommended energy conservation measures?"
            ]
        elif "conservation" in q or "measure" in q or "efficiency" in q or "outlier" in q:
            return [
                "What are the peak hours for residential electricity consumption in the UK?",
                "How does the energy whitepaper technically define outliers?",
                "What was the average consumption on the coldest day recorded?"
            ]
        elif "weather" in q or "cold" in q or "temperature" in q:
            return [
                "Which month in 2013 had the highest average daily consumption?",
                "Which 5 households recorded the highest daily consumption?",
                "What are the top recommended energy conservation measures?"
            ]
        else:
            return [
                "What are the peak hours for residential electricity consumption in the UK?",
                "Which 5 households recorded the highest daily consumption?",
                "What is the average consumption for Standard vs Time of Use tariffs?"
            ]

    def process_query(self, query: str, history: list = None, return_details: bool = False):
        print(f"\n--- Orchestrating Query: '{query}' ---")
        recorder, timing_token = start_timing(query=query)
        try:
            # 1. Refiner Agent (resolves intent, defaults, and prior conversation context)
            print("\n1. Refiner Agent analyzing intent...")
            refiner_output = self.refiner.refine(query, history=history)
            
            print(f"Intent: {refiner_output.intent}")
            print(f"Refined Query: {refiner_output.refined_query}")
            if refiner_output.assumptions:
                print(f"Assumptions: {'; '.join(refiner_output.assumptions)}")
            
            # 2. Routing
            doc_evidence = {}
            if refiner_output.requires_docs and self.docs_agent:
                print("\n2a. Docs Agent retrieving evidence...")
                t_docs = time.perf_counter()
                # Retrieve across all search queries and interleave round-robin to guarantee every sub-topic is represented
                search_queries = [query]
                if refiner_output.doc_plan and refiner_output.doc_plan.search_queries:
                    search_queries = refiner_output.doc_plan.search_queries[:4]
                    
                per_query_top = 3 if len(search_queries) > 1 else 6
                query_buckets = []
                for sq in search_queries:
                    ev = self.docs_agent.retrieve(sq, k=per_query_top)
                    query_buckets.append(ev.get("sources", []))

                t_merge = time.perf_counter()
                combined_sources = []
                seen_texts = set()
                max_len = max((len(b) for b in query_buckets), default=0)
                for idx in range(max_len):
                    for bucket in query_buckets:
                        if idx < len(bucket):
                            src = bucket[idx]
                            key = src.get("text", "")[:120]
                            if key not in seen_texts:
                                seen_texts.add(key)
                                combined_sources.append(src)

                doc_evidence = {"sources": combined_sources[:8]}
                record_step("docs", "dedupe_merge", (time.perf_counter() - t_merge) * 1000, unique_chunks=len(doc_evidence["sources"]))
                set_agent_total(
                    "docs",
                    (time.perf_counter() - t_docs) * 1000,
                    search_queries=len(search_queries),
                    sources_count=len(doc_evidence["sources"]),
                )
                print(f"Retrieved {len(doc_evidence.get('sources', []))} unique chunks across {len(search_queries)} search queries.")
            
            data_results = {}
            limitations = []
            data_models_used = []
            if refiner_output.requires_data:
                print("\n2b. Data Agent executing DuckDB queries...")
                data_output = self.data_agent.analyze(
                    refined_query=refiner_output.refined_query or query,
                    data_plan=refiner_output.data_plan.dict() if refiner_output.data_plan else {}
                )
                data_results = {
                    "status": data_output.status,
                    "queries": [q.dict() for q in data_output.queries],
                    "results": data_output.results,
                    "summary": data_output.summary
                }
                limitations = data_output.limitations
                data_models_used = data_output.models_used
                print(f"Status: {data_output.status}. Retrieved {data_output.summary.get('row_count', 0)} rows.")
                if data_output.status == "ERROR" and data_output.errors:
                    print(f"[DataAgent Errors] {data_output.errors}")
                
            # 3. Response Agent
            print("\n3. Response Agent synthesizing final answer...")
            final_answer, chart_payload = self.response_agent.synthesize(
                original_query=query,
                refined_query=refiner_output.refined_query or "",
                assumptions=refiner_output.assumptions,
                doc_evidence=doc_evidence,
                data_results=data_results,
                limitations=limitations,
                return_chart=True
            )
            
            print("\n--- FINAL ANSWER ---")
            print(final_answer)
            print("--------------------")

            models_used = {
                "refiner": self.refiner.model,
                "data": data_models_used if refiner_output.requires_data else ["not_invoked"],
                "response": self.response_agent.model
            }
            print(f"[models_used] Refiner: {models_used['refiner']} | Data: {models_used['data']} | Response: {models_used['response']}")

            timings = recorder.finalize()
            timings["models_used"] = models_used
            timings["requires_docs"] = bool(refiner_output.requires_docs)
            timings["requires_data"] = bool(refiner_output.requires_data)
            tot_tok = timings["tokens"]
            print(
                f"[tokens_used] input={tot_tok['input_tokens']} | "
                f"output={tot_tok['output_tokens']} | "
                f"thinking={tot_tok['thinking_tokens']} | "
                f"total={tot_tok['total_tokens']}"
            )
            timing_logger.info(json.dumps({"event": "query_timing", "query": query[:120], **timings}))
            
            if return_details:
                formatted_sources = []
                for s in doc_evidence.get("sources", []):
                    if s.get("low_relevance"):
                        continue
                    src_name = Path(s.get("source", "Document")).name
                    page_info = f" (Page {s['page']})" if s.get("page") else ""
                    formatted_sources.append({
                        "title": f"{src_name}{page_info}",
                        "text": s.get("text", "").strip(),
                        "relevance": round(float(s.get("relevance", 0)), 2)
                    })
                
                sql_list = [q.get("sql", "") for q in data_results.get("queries", [])] if data_results else []
                followups = self._generate_followups(query, refiner_output, data_results)
                
                return {
                    "response": final_answer,
                    "sources": formatted_sources,
                    "followups": followups,
                    "intent": refiner_output.intent,
                    "assumptions": refiner_output.assumptions,
                    "sql_queries": sql_list,
                    "data_rows": len(data_results.get("results", [])) if data_results else 0,
                    "chart": chart_payload,
                    "models_used": models_used,
                    "timings": timings,
                    "status": "success"
                }
                
            return final_answer
        finally:
            end_timing(timing_token)

    def stream_query(self, query: str, history: list = None):
        """
        Generator yielding structured SSE event dicts as each agent completes,
        and streaming real ResponseAgent tokens from Groq in real time.
        """
        print(f"\n--- Streaming Query: '{query}' ---")
        recorder, timing_token = start_timing(query=query)
        try:
            # 1. Refiner Agent
            yield {"type": "stage", "stage": "refining", "label": "Refining query…"}
            bind_recorder(recorder)
            refiner_output = self.refiner.refine(query, history=history)

            # 2a. Docs Agent
            doc_evidence = {}
            formatted_sources = []
            if refiner_output.requires_docs and self.docs_agent:
                yield {"type": "stage", "stage": "docs", "label": "Searching documents…"}
                bind_recorder(recorder)
                t_docs = time.perf_counter()
                search_queries = [query]
                if refiner_output.doc_plan and refiner_output.doc_plan.search_queries:
                    search_queries = refiner_output.doc_plan.search_queries[:4]
                per_query_top = 3 if len(search_queries) > 1 else 6
                query_buckets = [self.docs_agent.retrieve(sq, k=per_query_top).get("sources", []) for sq in search_queries]

                t_merge = time.perf_counter()
                combined_sources = []
                seen_texts = set()
                max_len = max((len(b) for b in query_buckets), default=0)
                for idx in range(max_len):
                    for bucket in query_buckets:
                        if idx < len(bucket):
                            src = bucket[idx]
                            key = src.get("text", "")[:120]
                            if key not in seen_texts:
                                seen_texts.add(key)
                                combined_sources.append(src)
                doc_evidence = {"sources": combined_sources[:8]}
                record_step("docs", "dedupe_merge", (time.perf_counter() - t_merge) * 1000, unique_chunks=len(doc_evidence["sources"]))
                set_agent_total(
                    "docs",
                    (time.perf_counter() - t_docs) * 1000,
                    search_queries=len(search_queries),
                    sources_count=len(doc_evidence["sources"]),
                )
                for s in doc_evidence.get("sources", []):
                    if s.get("low_relevance"):
                        continue
                    src_name = Path(s.get("source", "Document")).name
                    page_info = f" (Page {s['page']})" if s.get("page") else ""
                    formatted_sources.append({
                        "title": f"{src_name}{page_info}",
                        "text": s.get("text", "").strip(),
                        "relevance": round(float(s.get("relevance", 0)), 2),
                    })
                if formatted_sources:
                    yield {"type": "sources", "sources": formatted_sources}

            # 2b. Data Agent
            data_results = {}
            limitations = []
            data_models_used = []
            if refiner_output.requires_data:
                yield {"type": "stage", "stage": "data", "label": "Running DuckDB SQL…"}
                bind_recorder(recorder)
                data_output = self.data_agent.analyze(
                    refined_query=refiner_output.refined_query or query,
                    data_plan=refiner_output.data_plan.dict() if refiner_output.data_plan else {},
                )
                data_results = {
                    "status": data_output.status,
                    "queries": [q.dict() for q in data_output.queries],
                    "results": data_output.results,
                    "summary": data_output.summary,
                }
                limitations = data_output.limitations
                data_models_used = data_output.models_used

            # 3. Response Agent (real token streaming from Groq)
            yield {"type": "stage", "stage": "responding", "label": "Writing answer…"}
            bind_recorder(recorder)
            final_answer = ""
            chart_payload = None
            for kind, payload in self.response_agent.synthesize_stream(
                original_query=query,
                refined_query=refiner_output.refined_query or "",
                assumptions=refiner_output.assumptions,
                doc_evidence=doc_evidence,
                data_results=data_results,
                limitations=limitations,
            ):
                if kind == "meta":
                    chart_payload = payload.get("chart")
                    if chart_payload:
                        yield {"type": "chart", "chart": chart_payload}
                        bind_recorder(recorder)
                elif kind == "token":
                    yield {"type": "token", "text": payload}
                    bind_recorder(recorder)
                elif kind == "end":
                    final_answer = payload

            models_used = {
                "refiner": self.refiner.model,
                "data": data_models_used if refiner_output.requires_data else ["not_invoked"],
                "response": self.response_agent.model,
            }
            timings = recorder.finalize()
            timings["models_used"] = models_used
            timings["requires_docs"] = bool(refiner_output.requires_docs)
            timings["requires_data"] = bool(refiner_output.requires_data)
            tot_tok = timings["tokens"]
            print(
                f"[tokens_used] input={tot_tok['input_tokens']} | "
                f"output={tot_tok['output_tokens']} | "
                f"thinking={tot_tok['thinking_tokens']} | "
                f"total={tot_tok['total_tokens']}"
            )
            timing_logger.info(json.dumps({"event": "query_timing", "query": query[:120], **timings}))

            sql_list = [q.get("sql", "") for q in data_results.get("queries", [])] if data_results else []
            followups = self._generate_followups(query, refiner_output, data_results)
            yield {
                "type": "done",
                "response": final_answer,
                "sources": formatted_sources,
                "followups": followups,
                "intent": refiner_output.intent,
                "sql_queries": sql_list,
                "data_rows": len(data_results.get("results", [])) if data_results else 0,
                "chart": chart_payload,
                "models_used": models_used,
                "timings": timings,
                "status": "success",
            }
        except Exception as e:
            print(f"[STREAM ERROR] {e}")
            yield {"type": "error", "message": str(e)}
        finally:
            end_timing(timing_token)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Energy Intelligence API")

# Add CORS Middleware so frontend can communicate smoothly
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize orchestrator once on startup
orchestrator_instance = Orchestrator()


class QueryRequest(BaseModel):
    query: str

class QueryResponse(BaseModel):
    response: str

@app.post("/api/query", response_model=QueryResponse)
def query_endpoint(request: QueryRequest):
    """
    Single endpoint to process natural language queries through the multi-agent system.
    """
    final_answer = orchestrator_instance.process_query(request.query)
    return QueryResponse(response=final_answer)

# If run directly, start uvicorn
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("orchestrator:app",reload=True)
