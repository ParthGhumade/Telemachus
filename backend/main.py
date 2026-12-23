import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(message)s")
access_logger = logging.getLogger("telemachus.access")

# Ensure backend and project root are in sys.path
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.append(str(BACKEND_DIR))
sys.path.append(str(PROJECT_ROOT))

from orchestrator import Orchestrator

app = FastAPI(
    title="Telemachus Energy Intelligence API",
    description="Multi-agent RAG & DuckDB Analytics Platform for Smart Meter Energy Insights",
    version="1.0.0"
)

# Enable CORS for local development and container networking
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    if request.url.path not in ("/api/health", "/health"):
        ip = (
            request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown")
        )
        access_logger.info(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "event": "http_request",
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - start) * 1000, 2),
                    "ip": ip,
                    "ua": request.headers.get("user-agent", ""),
                    "referer": request.headers.get("referer", ""),
                }
            )
        )
    return response

# Lazy singleton orchestrator
_orchestrator = None

def get_orchestrator():
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = Orchestrator()
    return _orchestrator


from typing import List, Dict, Any, Optional

class QueryRequest(BaseModel):
    query: str
    history: List[Dict[str, Any]] = []


class QueryResponse(BaseModel):
    query: str
    response: str
    sources: List[Dict[str, Any]] = []
    followups: List[str] = []
    intent: Optional[str] = None
    sql_queries: List[str] = []
    data_rows: int = 0
    chart: Optional[Dict[str, Any]] = None
    models_used: Optional[Dict[str, Any]] = None
    timings: Optional[Dict[str, Any]] = None
    status: str = "success"


@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "service": "Telemachus Energy Intelligence",
        "duckdb": True,
        "chromadb": True
    }


@app.post("/api/query", response_model=QueryResponse)
def query_energy_intelligence(request: QueryRequest):
    if not request.query or not request.query.strip():
        raise HTTPException(status_code=400, detail="Query string cannot be empty.")
    
    try:
        orc = get_orchestrator()
        result = orc.process_query(request.query, history=request.history, return_details=True)
        if isinstance(result, dict):
            return QueryResponse(
                query=request.query,
                response=result.get("response", ""),
                sources=result.get("sources", []),
                followups=result.get("followups", []),
                intent=result.get("intent"),
                sql_queries=result.get("sql_queries", []),
                data_rows=result.get("data_rows", 0),
                chart=result.get("chart"),
                models_used=result.get("models_used"),
                timings=result.get("timings"),
                status=result.get("status", "success")
            )
        return QueryResponse(
            query=request.query,
            response=str(result),
            status="success"
        )
    except Exception as e:
        print(f"[API ERROR] Error processing query: {e}")
        return QueryResponse(
            query=request.query,
            response=f"An error occurred while analyzing your query: {str(e)}",
            status="error"
        )


@app.post("/api/query/stream")
def query_energy_intelligence_stream(request: QueryRequest):
    if not request.query or not request.query.strip():
        raise HTTPException(status_code=400, detail="Query string cannot be empty.")

    def event_generator():
        try:
            orc = get_orchestrator()
            for event in orc.stream_query(request.query, history=request.history):
                yield f"data: {json.dumps(event)}\n\n"
        except Exception as e:
            print(f"[STREAM API ERROR] {e}")
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# Mount frontend static files if available
frontend_dir = PROJECT_ROOT / "frontend"
if frontend_dir.exists():
    @app.get("/")
    def serve_frontend_index():
        index_file = frontend_dir / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return {"message": "Telemachus API is online. Frontend index.html not found."}

    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
