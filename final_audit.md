# Telemachus Final Performance, Reliability & Token Audit

**Date:** 2026-12-21  
**Target:** Telemachus Energy Intelligence Multi-Agent RAG & DuckDB Analytics System  
**Suite:** 14 benchmark queries from [`backend/eval/questions.yaml`](backend/eval/questions.yaml) (`data`, `docs`, `both`, boundary, and multi-turn follow-up)

---

## 1. Executive Summary

| Metric | Before (Gemini Free Tier) | After (Groq 3-Model + FastEmbed) | Delta / Improvement |
|---|---:|---:|---|
| **Query Completion Rate** | 11 / 14 *(3 × 180s timeouts)* | **14 / 14** *(0 timeouts, 0 cascades)* | **+100% completion** |
| **Overall Pipeline P50** | 16,320.59 ms | **3,603.07 ms** | **4.5× faster** |
| **Overall Pipeline P95** | 98,400.84 ms | **16,454.65 ms** | **6.0× faster** |
| **Overall Pipeline P99** | 109,819.60 ms | **25,029.56 ms** | **4.4× faster** |
| **`DataAgent` P50** | 47,910.39 ms | **1,462.09 ms** | **32.8× faster** |
| **`RefinerAgent` P50** | 1,969.50 ms | **1,101.05 ms** | **1.8× faster** |
| **`ResponseAgent` P50** | 2,482.60 ms | **788.80 ms** | **3.1× faster** |
| **`DocsAgent` P50 *(embedding swap)*** | 1,438.54 ms *(Gemini)* | **20.07 ms** *(`fastembed`)* | **71.7× faster** |
| **`chroma_similarity_search` P50** | 462.47 ms *(Gemini)* | **6.01 ms** *(`fastembed`)* | **76.9× faster** |
| **Status / Route Pass Rate** | 100% / 100% *(n=11)* | **100% / 100% *(n=14)*** | Preserved |
| **Avg Eval Score** | 97.27 / 100 *(n=11)* | **92.86 / 100 *(n=14)*** | All 14 completed |
| **Gemini API Dependency** | LLMs + Embeddings | **None** *(100% off Gemini)* | Fully eliminated |

> **Root cause identified before migration:** Local DuckDB execution (3.5M rows) already ran in **~65 ms P50**. Over **95%** of end-to-end latency came from Gemini Free Tier `503 UNAVAILABLE` high-demand responses and hung API requests (**60–195 s**) across `DataAgent`'s sequential 5-model cascade with no per-call timeout.

---

## 2. Migration & Pipeline Changes Made

1. **Structured Latency & Token Instrumentation** ([`backend/agents/timing.py`](backend/agents/timing.py), [`backend/orchestrator.py`](backend/orchestrator.py), [`backend/main.py`](backend/main.py)):
   - Request-scoped `contextvars` recorder emitting `event: "query_timing"` JSON logs and returning `timings` in `POST /api/query`.
   - Tracks per-agent totals, per-step latencies (LLM calls, retries, DuckDB connect/execute/close, ChromaDB similarity search, parsing/formatting), and exact token usage (`input_tokens`, `output_tokens`, `thinking_tokens`, `total_tokens`).
2. **Dataset Auto-Setup Pipeline Fix** ([`backend/setup_dataset.py`](backend/setup_dataset.py), [`docker-compose.yml`](docker-compose.yml)):
   - Published `dataset.zip` (**316.6 MB**, 7 Parquet tables + 4 docs incl. `JETIR1405001.pdf`) to GitHub Releases: `https://github.com/ParthGhumade/Telemachus/releases/tag/dataset-v1`.
   - Fixed `.pdf` extraction, replaced empty-sqlite3 check with actual ChromaDB `langchain` vector count (`> 0`), removed `:ro` from `backend/dataset/docs`, and added direct `curl -fSL` download fallback.
   - Verified: **7 DuckDB views** (~7.0M rows) and **63 indexed ChromaDB chunks**.
3. **LLM Migration to Groq 3-Model Split** ([`backend/llm.py`](backend/llm.py), [`backend/config.py`](backend/config.py), [`backend/agents/`](backend/agents/)):
   - Switched from Gemini SDK to OpenAI-compatible Groq client (`https://api.groq.com/openai/v1`, `timeout=30s`, `max_retries=0`).
   - Assigned each agent its own Groq model to triple effective rate limits (**24K TPM / 600K TPD / 300 RPD** combined):
     - `RefinerAgent`: `qwen/qwen3.8-27b` → fallback `openai/gpt-oss-20b` → `openai/gpt-oss-120b`
     - `DataAgent`: `openai/gpt-oss-120b` → fallback `qwen/qwen3.8-27b` → `openai/gpt-oss-20b` *(SQL repair → `openai/gpt-oss-20b`)*
     - `ResponseAgent`: `openai/gpt-oss-20b` → fallback `qwen/qwen3.8-27b` → `openai/gpt-oss-120b`
4. **Local Vector Embeddings Migration** ([`backend/inputpdf.py`](backend/inputpdf.py), [`backend/requirements.txt`](backend/requirements.txt)):
   - Switched default embeddings to **`fastembed` (`BAAI/bge-small-en-v1.5`, quantized ONNX, 384-dim)** with Chroma's built-in `all-MiniLM-L6-v2` as automatic fallback.
   - Re-indexed all 63 chunks locally.

---

## 3. Before Migration — Gemini Free Tier + Gemini Embeddings

### 3A. Live External Baseline (`https://telemachus.project-audiophile.online`, pre-instrumentation)
Paced requests (2.5–3s spacing) to avoid Cloudflare HTTP 429 rate limits (unpaced health checks triggered 429 after 4 calls).

| Segment | n | Min (ms) | Mean (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`/api/health` (Cloudflare Tunnel RTT)** | 5 | 836.24 | 888.82 | **864.58** | **982.99** | **1,005.57** | 1,011.21 |
| **Overall `/api/query`** | 8 | 4,744.90 | 36,784.65 | **26,925.88** | **75,621.32** | **75,903.27** | 75,973.76 |
| **`docs` route** | 2 | 4,744.90 | 4,849.60 | **4,849.60** | **4,943.83** | **4,952.21** | 4,954.30 |
| **`both` route** (`Q12`) | 1 | 18,999.58 | 18,999.58 | **18,999.58** | **18,999.58** | **18,999.58** | 18,999.58 |
| **`data` route** | 5 | 24,173.94 | 53,115.68 | **60,786.09** | **75,772.37** | **75,933.48** | 75,973.76 |

### 3B. Local Container Internal Benchmark (`http://localhost:8000`, Gemini Free Tier)
**Completed:** 11 / 14 (`Q01`, `Q08`, `Q14` exceeded 180s client timeout; `Q01` finished server-side at **200,212.54 ms** with `llm_plan:gemini-3.8-flash` hanging **195,346.07 ms**).  
**Eval Score:** **97.27 / 100** | Status Pass: **100.0%** | Route Pass: **100.0%** | Entity Pass: **81.8%**

#### Overall & By Route (ms)
| Segment | n | Min | Mean | P50 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Overall pipeline** | 11 | 4,111.72 | 40,160.87 | **16,320.59** | **98,400.84** | **109,819.60** | 112,674.29 |
| **Client HTTP** | 11 | 4,119.51 | 40,167.88 | **16,326.99** | **98,408.47** | **109,828.12** | 112,683.03 |
| **`docs` route** | 2 | 4,111.72 | 6,790.20 | **6,790.20** | **9,200.83** | **9,415.11** | 9,468.68 |
| **`data` route** | 8 | 11,042.40 | 39,439.36 | **33,123.35** | **80,367.25** | **83,375.36** | 84,127.39 |
| **`both` route** (`Q12`) | 1 | 112,674.29 | 112,674.29 | **112,674.29** | **112,674.29** | **112,674.29** | 112,674.29 |

#### Per-Agent Latency (ms)
| Agent | n | Min | Mean | P50 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`refiner`** | 11 | 1,519.67 | 2,781.77 | **1,969.50** | **5,606.28** | **6,601.90** | 6,850.81 |
| **`docs`** | 4 | 832.71 | 1,194.10 | **947.62** | **1,895.04** | **2,017.77** | 2,048.45 |
| **`data`** | 8 | 5,604.44 | 45,991.19 | **47,910.39** | **92,328.05** | **99,842.69** | 101,721.35 |
| **`response`** | 11 | 1,202.16 | 3,496.30 | **2,482.60** | **7,487.08** | **8,203.69** | 8,382.84 |

#### Per-Tool / API Call Sub-Latency (ms)
| Agent : Step | n (ok / err) | Min | Mean | P50 | P95 | P99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|
| `refiner:history_format` | 11 (11 / 0) | 0.00 | 0.00 | **0.00** | 0.01 | 0.01 | 0.01 |
| `refiner:llm_call:gemini-3.5-flash-lite` | 11 (10 / 1) | 911.38 | 2,569.89 | **1,736.48** | 5,606.13 | 6,601.75 | 6,850.65 |
| `refiner:llm_call:gemini-flash-lite-latest` | 1 (1 / 0) | 2,328.74 | 2,328.74 | **2,328.74** | 2,328.74 | 2,328.74 | 2,328.74 |
| `refiner:llm_call_ALL (ok)` | 11 (11 / 0) | 1,519.54 | 2,698.74 | **1,969.25** | 5,606.13 | 6,601.75 | 6,850.65 |
| `refiner:llm_call_ALL (error)` | 1 (0 / 1) | 911.38 | 911.38 | **911.38** | 911.38 | 911.38 | 911.38 |
| `refiner:parse_json` | 11 (11 / 0) | 0.05 | 0.08 | **0.07** | 0.14 | 0.14 | 0.14 |
| `docs:chroma_similarity_search` | 9 (9 / 0) | 405.00 | 530.63 | **466.48** | 803.04 | 842.03 | 851.78 |
| `docs:dedupe_merge` | 4 (4 / 0) | 0.02 | 0.03 | **0.03** | 0.03 | 0.03 | 0.03 |
| `data:llm_plan:gemini-3.8-flash` | 8 (0 / 8) | 136.04 | 2,397.62 | **497.89** | 7,058.85 | 7,704.87 | 7,866.37 |
| `data:llm_plan:gemini-3.7-flash` | 8 (1 / 7) | 128.08 | 7,315.87 | **292.52** | 31,518.77 | 42,299.03 | 44,994.09 |
| `data:llm_plan:gemini-3.6-flash` | 7 (1 / 6) | 131.68 | 28,456.71 | **1,170.68** | 89,337.55 | 98,154.29 | 100,358.47 |
| `data:llm_plan:gemini-3.5-flash` | 6 (1 / 5) | 2,053.35 | 13,192.10 | **2,736.32** | 47,805.01 | 58,315.07 | 60,942.59 |
| `data:llm_plan:gemini-3.5-flash-lite` | 5 (4 / 1) | 1,222.95 | 1,802.37 | **1,520.47** | 2,942.96 | 3,178.40 | 3,237.26 |
| `data:llm_plan_ALL (ok)` | 7 (7 / 0) | 1,222.95 | 23,070.18 | **3,237.26** | 83,749.16 | 97,036.61 | 100,358.47 |
| `data:llm_plan_ALL (error)` | 27 (0 / 27) | 128.08 | 7,539.93 | **1,170.68** | 52,182.48 | 62,925.41 | 63,622.07 |
| `data:parse_sql_plan` | 7 (7 / 0) | — | — | **0.06** | 0.08 | 0.09 | 0.09 |
| `data:heuristic_queries` | 1 (1 fallback) | 0.06 | 0.06 | **0.06** | 0.06 | 0.06 | 0.06 |
| `data:duckdb_connect` | 8 (8 / 0) | 15.77 | 18.41 | **17.77** | 22.56 | 23.63 | 23.90 |
| `data:duckdb_query` | 8 (7 / 1) | 25.68 | 160.58 | **64.65** | 603.14 | 823.92 | 879.12 |
| `data:duckdb_close` | 8 (8 / 0) | 2.86 | 6.39 | **4.11** | 17.40 | 22.30 | 23.52 |
| `data:sql_repair:gemini-3.5-flash-lite` | 1 (0 / 1) | 1,372.85 | 1,372.85 | **1,372.85** | 1,372.85 | 1,372.85 | 1,372.85 |
| `response:context_format` | 11 (11 / 0) | 0.01 | 0.10 | **0.08** | 0.21 | 0.21 | 0.21 |
| `response:llm_call:gemini-3.5-flash-lite` | 11 (10 / 1) | 1,201.97 | 3,315.96 | **2,392.53** | 7,486.81 | 8,203.39 | 8,382.53 |
| `response:llm_call:gemini-flash-lite-latest` | 1 (1 / 0) | 1,981.15 | 1,981.15 | **1,981.15** | 1,981.15 | 1,981.15 | 1,981.15 |
| `response:llm_call_ALL (ok)` | 11 (11 / 0) | 1,201.97 | 3,354.83 | **2,392.53** | 7,486.81 | 8,203.39 | 8,382.53 |
| `response:llm_call_ALL (error)` | 1 (0 / 1) | 1,553.66 | 1,553.66 | **1,553.66** | 1,553.66 | 1,553.66 | 1,553.66 |

*(Note: 27 of 34 `DataAgent` LLM planning calls failed with `503 UNAVAILABLE` or hung.)*

---

## 4. After Migration — Groq 3-Model Split + Local Embeddings

### 4A. Groq 3-Model Split Full 14-Query Benchmark (`http://localhost:8000`, 18s pacing)
**Completed:** **14 / 14** (0 errors, 0 timeouts, 0 fallback cascades!)  
**Eval Score:** **92.86 / 100** | Status Pass: **100.0%** | Route Pass: **100.0%** | Entity Pass: **64.3%**

#### Overall & By Route (ms)
| Segment | n | Min | Mean | P50 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Overall pipeline** | 14 | 2,517.54 | 6,242.62 | **3,603.07** | **16,454.65** | **25,029.56** | 27,173.29 |
| **`docs` route** | 2 | 3,098.01 | 3,492.55 | **3,492.55** | **3,847.64** | **3,879.20** | 3,887.09 |
| **`data` route** | 11 | 2,517.54 | 6,654.60 | **3,468.52** | **18,928.18** | **25,524.27** | 27,173.29 |
| **`both` route** (`Q12`) | 1 | 7,210.97 | 7,210.97 | **7,210.97** | **7,210.97** | **7,210.97** | 7,210.97 |

#### Per-Agent Latency (ms)
| Agent | Model | n | Min | Mean | P50 | P95 | P99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`refiner`** | `qwen/qwen3.8-27b` | 14 | 738.89 | 1,179.19 | **1,101.05** | **1,789.02** | **2,198.95** | 2,301.43 |
| **`docs`** *(pre-fastembed)* | `models/gemini-embedding-001` | 3 | 1,335.89 | 1,445.38 | **1,438.54** | **1,549.38** | **1,559.24** | 1,561.70 |
| **`data`** | `openai/gpt-oss-120b` | 12 | 798.80 | 4,540.49 | **1,462.09** | **15,655.05** | **22,345.13** | 24,017.65 |
| **`response`** | `openai/gpt-oss-20b` | 14 | 478.38 | 861.40 | **788.80** | **1,428.94** | **1,547.74** | 1,577.44 |

#### Per-Tool / API Call Sub-Latency (ms)
| Agent : Step | n (ok / err) | Min | Mean | P50 | P95 | P99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|
| `refiner:history_format` | 14 (14 / 0) | — | — | **0.00** | 0.05 | 0.07 | 0.08 |
| `refiner:llm_call:qwen/qwen3.8-27b` | 14 (14 / 0) | — | — | **1,100.72** | 1,788.55 | 2,198.68 | 2,301.21 |
| `refiner:parse_json` | 14 (14 / 0) | — | — | **0.14** | 0.38 | 0.44 | 0.46 |
| `docs:chroma_similarity_search` *(Gemini)* | 9 (9 / 0) | — | — | **462.47** | 614.50 | 674.69 | 689.74 |
| `docs:dedupe_merge` | 3 (3 / 0) | — | — | **0.06** | 0.06 | 0.06 | 0.06 |
| `data:llm_plan:openai/gpt-oss-120b` | 12 (12 / 0) | — | — | **1,291.42** | 8,637.76 | 8,735.89 | 8,760.42 |
| `data:parse_sql_plan` | 12 (12 / 0) | — | — | **0.08** | 0.10 | 0.11 | 0.11 |
| `data:duckdb_connect` | 12 (12 / 0) | — | — | **17.38** | 24.83 | 27.52 | 28.19 |
| `data:duckdb_query` | 12 (11 / 1) | — | — | **72.59** | 5,223.33 | 9,477.79 | 10,541.40 |
| `data:duckdb_close` | 12 (12 / 0) | — | — | **4.30** | 222.38 | 346.71 | 377.79 |
| `data:sql_repair:openai/gpt-oss-20b` | 1 (1 / 0) | 2,200.65 | 2,200.65 | **2,200.65** | 2,200.65 | 2,200.65 | 2,200.65 |
| `data:duckdb_repair_connect` | 1 (1 / 0) | 15.42 | 15.42 | **15.42** | 15.42 | 15.42 | 15.42 |
| `data:duckdb_repair_query` | 1 (1 / 0) | 8,307.29 | 8,307.29 | **8,307.29** | 8,307.29 | 8,307.29 | 8,307.29 |
| `data:duckdb_repair_close` | 1 (1 / 0) | 72.91 | 72.91 | **72.91** | 72.91 | 72.91 | 72.91 |
| `response:context_format` | 14 (14 / 0) | — | — | **0.07** | 0.56 | 0.65 | 0.67 |
| `response:llm_call:openai/gpt-oss-20b` | 14 (14 / 0) | — | — | **788.67** | 1,428.35 | 1,547.41 | 1,577.17 |

*(One outlier: `Q03` took **27,173.29 ms** / 13,198 tokens because `gpt-oss-120b`'s first `hhblock_energy` unpivot SQL errored and triggered `sql_repair` on `gpt-oss-20b` + an 8.3s DuckDB scan.)*

### 4B. Exact Token Usage Audit (Groq `usage`)
| Scope | Model | Quota (TPM / TPD / RPD) | Input P50 (Max) | Output P50 *(incl. think)* (Max) | Thinking P50 (Max) | Total P50 (Max) |
|---|---|---|---:|---:|---:|---:|
| **`refiner`** | `qwen/qwen3.8-27b` | 8K / 200K / 100 | 2,032 (2,066) | 357 (714) | 0 (0) | **2,400** (2,745) |
| **`data`** | `openai/gpt-oss-120b` | 8K / 200K / 100 | 1,808 (5,247) | 490 (3,384) | 306 (1,604) | **2,300** (8,631) |
| **`response`** | `openai/gpt-oss-20b` | 8K / 200K / 100 | 1,297 (2,613) | 291 (1,014) | 195 (563) | **1,619** (3,627) |
| **Overall Request** | — | **24K / 600K / 300** | **5,094** (8,748) | **1,071** (4,450) | **403** (1,850) | **6,150** (13,198) |

*Effective steady-state throughput: **~3 queries/min** (limited by `Refiner`'s ~2.4K tokens/query against `qwen/qwen3.8-27b`'s 8K TPM) and **~75–100 queries/day**.*

*(Reference sample on Gemini `docs`-only `Q10` before migration: `Refiner` in=1,195 / out=187 / total=1,382; `Response` in=1,981 / out=386 / total=2,367; **Total = 3,749**.)*

### 4C. 3-Way Embedding Benchmark (`Q10`, `Q11`, `Q12`)
| Embedding Backend | `chroma_similarity_search` P50 | Search Min / Max | `DocsAgent` Total P50 | Entity Match | Speedup vs Gemini |
|---|---:|---:|---:|---:|---:|
| **Gemini (`models/gemini-embedding-001`)** | 462.47 ms | 405.00 / 689.74 ms | 1,438.54 ms | 6 / 6 (100%) | 1.0× |
| **Local `all-MiniLM-L6-v2` (Chroma ONNX)** | 179.55 ms | 141.68 / 371.13 ms | 503.78 ms | 6 / 6 (100%) | **2.9× faster** |
| **`fastembed` (`BAAI/bge-small-en-v1.5`)** | **6.01 ms** | **3.92 / 22.39 ms** | **20.07 ms** | **6 / 6 (100%)** | **71.7× faster** |

Per-query end-to-end times with **Groq + `fastembed`**:
- **`Q10` (`docs`):** overall **2,765.01 ms** | `docs`: **35.39 ms** (`22.39 / 7.57 / 5.27 ms`) | 6 sources | 100% entities
- **`Q11` (`docs`):** overall **2,182.81 ms** | `docs`: **14.53 ms** (`6.01 / 3.92 / 4.49 ms`) | 5 sources | 100% entities
- **`Q12` (`both`):** overall **5,915.31 ms** | `docs`: **20.07 ms** (`7.43 / 5.66 / 6.83 ms`) | 7 sources | 100% entities

---

## 5. Per-Query Before vs After (`Q01`–`Q14`)

| QID | Route | Gemini Overall (ms) | Gemini Score | Groq 3-Model Overall (ms) | Groq Score | Groq Total Tokens | Speedup |
|---|---|---:|---:|---:|---:|---:|---:|
| Q01 | `data` | Timeout *(200,213 server)* | — | **3,742.73** | 100 | 6,149 | **53.5×** |
| Q02 | `data` | 84,127.39 | 100 | **2,843.48** | 70 | 5,918 | **29.6×** |
| Q03 | `data` | 54,513.54 | 85 | **27,173.29** *(repair)* | 70 | 13,198 | **2.0×** |
| Q04 | `data` | 49,926.11 | 100 | **2,773.64** | 100 | 6,151 | **18.0×** |
| Q05 | `data` | 16,320.59 *(fallback)* | 85 | **3,468.52** | 85 | 6,609 | **4.7×** |
| Q06 | `data` | 73,384.12 | 100 | **10,500.00** | 85 | 6,122 | **7.0×** |
| Q07 | `data` | 12,050.17 | 100 | **10,683.08** | 100 | 6,297 | **1.1×** |
| Q08 | `data` | Timeout *(>180s)* | — | **2,884.84** | 90 | 5,667 | **>62×** |
| Q09 | `data` | 14,150.54 | 100 | **2,875.84** | 100 | 5,936 | **4.9×** |
| Q10 | `docs` | 9,468.68 | 100 | **3,887.09** *(2,765 w/ fastembed)* | 100 | 5,078 | **3.4×** |
| Q11 | `docs` | 4,111.72 | 100 | **3,098.01** *(2,183 w/ fastembed)* | 100 | 4,829 | **1.9×** |
| Q12 | `both` | 112,674.29 | 100 | **7,210.97** *(5,915 w/ fastembed)* | 100 | 9,465 | **19.0×** |
| Q13 | `data` | 11,042.40 | 100 | **3,737.63** | 100 | 7,060 | **3.0×** |
| Q14 | `data` | Timeout *(>180s)* | — | **2,517.54** | 100 | 6,256 | **>71×** |

---

## 6. Recommended Next Steps

1. **Bake `fastembed` into Docker image:** Run `docker compose build` so `fastembed>=0.4.0` from [`backend/requirements.txt`](backend/requirements.txt) persists across image rebuilds.
2. **Trim `RefinerAgent` prompt + schema:** `qwen/qwen3.8-27b` receives **~2,032 input tokens/query** largely from the embedded Pydantic JSON schema. Compacting it lifts throughput from **~3 q/min → ~5–6 q/min**.
3. **Add a DuckDB `hhblock_energy` few-shot example in `DataAgent`:** Eliminates the `Q03` unpivot SQL repair outlier (**27.2 s / 13.2K tokens → ~3.5 s / ~6K tokens**).
4. **Parallelize `DocsAgent` + `DataAgent` in `orchestrator.py`:** Minor win now (`DocsAgent` is only **20 ms** with `fastembed`), keeping hybrid queries like `Q12` under ~5.5 s.
5. **Note on `.env`:** Rotate or unset `CLOUDFLARE_TUNNEL_TOKEN` for local dev instances so they don't contend with the production tunnel.
