"""
Lightweight structured latency instrumentation for Telemachus.
Tracks per-agent totals and per-step sub-latencies (LLM API calls, retries,
DuckDB connect/execute/fetchdf, ChromaDB similarity search, formatting)
using contextvars so nested calls are isolated per request.
"""

from contextvars import ContextVar
from datetime import datetime, timezone
import time
from typing import Any, Dict, List, Optional


class TimingRecorder:
    def __init__(self, query: str = ""):
        self.query = query
        self.started_at = time.perf_counter()
        self.ts = datetime.now(timezone.utc).isoformat()
        self.agents: Dict[str, Dict[str, Any]] = {}

    def ensure_agent(self, agent: str) -> Dict[str, Any]:
        if agent not in self.agents:
            self.agents[agent] = {
                "total_ms": 0.0,
                "steps": [],
            }
        return self.agents[agent]

    def set_agent_total(self, agent: str, ms: float, **meta: Any) -> None:
        bucket = self.ensure_agent(agent)
        bucket["total_ms"] = round(ms, 2)
        for k, v in meta.items():
            bucket[k] = v

    def record_step(self, agent: str, name: str, ms: float, status: str = "ok", **meta: Any) -> None:
        bucket = self.ensure_agent(agent)
        entry: Dict[str, Any] = {
            "step": name,
            "ms": round(ms, 2),
            "status": status,
        }
        entry.update(meta)
        bucket["steps"].append(entry)

    def finalize(self) -> Dict[str, Any]:
        overall_ms = round((time.perf_counter() - self.started_at) * 1000, 2)
        return {
            "ts": self.ts,
            "overall_ms": overall_ms,
            "agents": self.agents,
        }


_current_recorder: ContextVar[Optional[TimingRecorder]] = ContextVar(
    "telemachus_timing_recorder", default=None
)


def start_timing(query: str = "") -> tuple[TimingRecorder, Any]:
    recorder = TimingRecorder(query=query)
    token = _current_recorder.set(recorder)
    return recorder, token


def end_timing(token: Any) -> None:
    _current_recorder.reset(token)


def get_recorder() -> Optional[TimingRecorder]:
    return _current_recorder.get()


def record_step(agent: str, name: str, ms: float, status: str = "ok", **meta: Any) -> None:
    rec = _current_recorder.get()
    if rec is not None:
        rec.record_step(agent, name, ms, status=status, **meta)


def set_agent_total(agent: str, ms: float, **meta: Any) -> None:
    rec = _current_recorder.get()
    if rec is not None:
        rec.set_agent_total(agent, ms, **meta)
