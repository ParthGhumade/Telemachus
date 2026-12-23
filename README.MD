<p align="center">
  <img src="assets/telemachus-banner.jpg" alt="Telemachus — Energy Data & Document Q&A" width="100%" />
</p>

<p align="center">
  <strong>Ask plain-English questions about smart meter energy data and energy documents.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11+-blue.svg" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688.svg" alt="FastAPI">
  <img src="https://img.shields.io/badge/DuckDB-SQL_Analytics-FFF000.svg?colorA=black" alt="DuckDB">
  <img src="https://img.shields.io/badge/ChromaDB-Document_Search-orange.svg" alt="ChromaDB">
  <img src="https://img.shields.io/badge/Groq-LLM_Inference-F55036.svg" alt="Groq">
  <img src="https://img.shields.io/badge/FastEmbed-Local_Embeddings-2D6A4F.svg" alt="FastEmbed">
</p>

---

## Overview

**Telemachus** is a question-answering app for smart meter energy data and energy reference documents.

Instead of asking a language model to guess numbers, Telemachus splits the work:
- **DuckDB** runs exact SQL queries to calculate totals, averages, and trends.
- **ChromaDB** searches reference documents using local offline embeddings (`BAAI/bge-small-en-v1.5`).
- **Groq** handles language understanding, SQL generation, and writing the final answer.

It ships with **Lumen**, a lightweight web chat interface with live streaming responses, charts, source links, and step timings.

---

## Features

- **Exact Numbers from Real Data** — Calculations run in DuckDB, not guessed by the LLM.
- **Local Document Search** — Offline embeddings via FastEmbed + ChromaDB; no extra embedding API key needed.
- **Smart Routing** — Automatically picks data queries, document search, or both.
- **Live Streaming & Charts** — Streams answers token-by-token and renders Chart.js graphs in the Lumen UI.
- **Sources & Timings** — Shows the SQL queries, document excerpts, and how long each step took.
- **Resilient API Calls** — Per-step timeouts and automatic SQL repair if a query fails.

---

## How It Works

```mermaid
flowchart TD
    Q([Your Question]) --> Refiner[Refiner Agent\nUnderstands intent & picks sources]
    Refiner -->|Needs data| DataAgent[Data Agent\nWrites & runs SQL]
    Refiner -->|Needs docs| DocsAgent[Docs Agent\nSearches documents]
    DataAgent --> DuckDB[(DuckDB)]
    DocsAgent --> ChromaDB[(ChromaDB)]
    DuckDB --> Response[Response Agent\nWrites answer, chart & sources]
    ChromaDB --> Response
    Response --> UI([Streamed Answer in Lumen UI])
```

| Component | What It Does | Default Model / Tool |
|---|---|---|
| **Refiner Agent** | Interprets your question and picks the right sources. | `qwen/qwen3.8-27b` (Groq) |
| **Data Agent** | Writes DuckDB SQL, executes it, and repairs failed queries. | `openai/gpt-oss-120b` (Groq), DuckDB |
| **Docs Agent** | Retrieves matching passages with page numbers. | `BAAI/bge-small-en-v1.5` (local), ChromaDB |
| **Response Agent** | Combines results into a streamed answer with citations and chart data. | `openai/gpt-oss-20b` (Groq) |
| **Orchestrator & API** | Connects the agents, tracks timings, and serves the app. | FastAPI, Uvicorn |

---

## Quick Start

You only need Docker and a **Groq API key** from [console.groq.com](https://console.groq.com/).

```bash
# 1. Create your .env file and set GROQ_API_KEY
cp .env.example .env

# 2. Build and start
docker compose up -d

# 3. Check logs for your live public URL
docker compose logs -f
```

The container automatically downloads the dataset, initializes DuckDB and ChromaDB, serves the Lumen UI at `http://localhost:8000`, and opens a temporary Cloudflare Tunnel URL.

---

## Environment Variables

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | **Yes** | Groq API key for all LLM calls |
| `CLOUDFLARE_TUNNEL_TOKEN` | No | Use a custom persistent Cloudflare Tunnel instead of a temporary URL |

Model and timeout defaults live in [backend/config.py](backend/config.py).

---

## License

MIT License
