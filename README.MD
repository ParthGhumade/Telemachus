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

**Telemachus** is a question-answering app built for smart meter energy data (2011–2014) and energy reference documents.

Instead of asking a language model to guess numbers, Telemachus splits the work:
- **DuckDB** runs exact SQL queries directly on Parquet files to calculate totals, averages, and trends.
- **ChromaDB** searches local `.txt`, `.md`, and `.pdf` documents using offline embeddings (`BAAI/bge-small-en-v1.5`).
- **Groq** handles language understanding, SQL generation, and writing the final answer.

It ships with **Lumen**, a lightweight web chat interface with live streaming responses, charts, source links, and timing details.

---

## Features

- **Exact Numbers from Real Data** — Questions about consumption, tariffs, households, or weather are answered with SQL executed in DuckDB, not estimates.
- **Document Search (Local & Offline)** — Documents are indexed locally with FastEmbed (`BAAI/bge-small-en-v1.5`) into ChromaDB—no extra embedding API key required.
- **Smart Question Routing** — Automatically decides whether a question needs data queries, document search, or both.
- **Live Streaming & Charts** — Streams answers token-by-token (`POST /api/query/stream`) and renders Chart.js graphs directly in the Lumen UI.
- **Sources & Step Timings** — Shows which SQL queries and document excerpts were used, along with how long each step took.
- **Resilient API Calls** — Uses per-step timeouts and fallbacks (including automatic SQL repair if a query fails).
- **One-Command Docker Setup** — Downloads and extracts the dataset, builds DuckDB views, indexes documents, starts the app, and opens a Cloudflare Tunnel for sharing.

---

## How It Works

```mermaid
flowchart TD
    Q([Your Question]) --> Refiner[Refiner Agent\nUnderstands intent & picks sources]
    Refiner -->|Needs data| DataAgent[Data Agent\nWrites & runs SQL]
    Refiner -->|Needs docs| DocsAgent[Docs Agent\nSearches documents]
    DataAgent --> DuckDB[(DuckDB\nParquet Files)]
    DocsAgent --> ChromaDB[(ChromaDB\nLocal Vectors)]
    DuckDB --> Response[Response Agent\nWrites answer, chart & sources]
    ChromaDB --> Response
    Response --> UI([Streamed Answer in Lumen UI])
```

| Component | What It Does | Default Model / Tool |
|---|---|---|
| **Refiner Agent** | Interprets your question (and chat history) and plans what data or documents to fetch. | `qwen/qwen3.8-27b` (Groq) |
| **Data Agent** | Writes DuckDB SQL, runs it over Parquet files, and repairs queries if they error. | `openai/gpt-oss-120b` (Groq), DuckDB |
| **Docs Agent** | Searches indexed documents and returns the closest matching passages with page numbers. | `BAAI/bge-small-en-v1.5` (local), ChromaDB |
| **Response Agent** | Combines SQL results and document excerpts into a streamed answer with citations and chart data. | `openai/gpt-oss-20b` (Groq) |
| **Orchestrator & API** | Connects the agents, tracks timings, and serves the REST + SSE API and Lumen frontend. | FastAPI, Uvicorn |

---

## Dataset Overview

The included smart meter dataset covers **November 23, 2011 – February 28, 2014** and is registered as 7 DuckDB views:

- `energy_data` — Daily per-household summaries (`energy_mean`, `energy_median`, `energy_max`, `energy_min`, `energy_std`, `energy_sum`, `energy_count`).
- `hhblock_energy` — Half-hourly block readings (`hh_0` through `hh_47`).
- `households` — Household IDs (`LCLid`), tariff type (`stdorToU`), and ACORN group.
- `weather_daily` / `weather_hourly` — Temperature, humidity, wind, cloud cover, and weather summaries.
- `acorn_details` — Demographic classification details.
- `uk_bank_holidays` — Holiday dates for calendar comparisons.

---

## Project Structure

```text
Telemachus/
├── assets/
│   └── telemachus-banner.jpg  # README banner image
├── backend/
│   ├── agents/
│   │   ├── refiner.py         # Question parsing & routing
│   │   ├── data_agent.py      # SQL generation, repair & execution
│   │   ├── response.py        # Answer synthesis & streaming
│   │   ├── context_format.py  # Formats data/doc context for prompts
│   │   ├── schema_context.py  # DuckDB schema descriptions
│   │   ├── timing.py          # Per-step timing tracker
│   │   └── utils.py           # JSON and text helpers
│   ├── eval/                  # Evaluation scripts and question sets
│   ├── config.py              # Settings, model defaults & paths
│   ├── database.py            # DuckDB setup & view registration
│   ├── inputpdf.py            # Document loading, chunking & ChromaDB search
│   ├── llm.py                 # Groq OpenAI-compatible client & streaming
│   ├── orchestrator.py        # Runs the agent pipeline
│   ├── setup_dataset.py       # Auto-downloads/extracts dataset & initializes DBs
│   ├── main.py                # FastAPI server & static frontend mount
│   └── requirements.txt       # Python dependencies
├── documentation/             # Architecture notes, PRD, prompts & failure analysis
├── frontend/
│   └── index.html             # Lumen chat interface
├── tests/                     # Pipeline tests
├── Dockerfile
├── docker-compose.yml
├── docker-entrypoint.sh
├── .env.example
└── README.MD
```

---

## Quick Start with Docker (Recommended)

You only need a **Groq API key**. Embeddings run locally, so no Gemini key is required.

```bash
# 1. Create your .env file and set GROQ_API_KEY
cp .env.example .env

# 2. Build and start the container
docker compose up -d

# 3. View logs to get the public Cloudflare Tunnel URL
docker compose logs -f
```

On first start, the container automatically:
1. Uses your local `dataset.zip` (or downloads it from the GitHub Release).
2. Extracts Parquet files and documents.
3. Creates DuckDB views and indexes documents into ChromaDB.
4. Starts the server at `http://localhost:8000` (API docs at `http://localhost:8000/docs`).
5. Opens a temporary `trycloudflare.com` URL (or uses your custom domain if `CLOUDFLARE_TUNNEL_TOKEN` is set).

---

## Running Locally (Without Docker)

### Prerequisites

- **Python 3.11+**
- **Groq API key** from [console.groq.com](https://console.groq.com/)

### Setup

```bash
git clone https://github.com/ParthGhumade/Telemachus.git
cd Telemachus

python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r backend/requirements.txt
cp .env.example .env
# Edit .env and add your GROQ_API_KEY
```

### Prepare Data & Index Documents

If you have `dataset.zip` in the project root (or want it downloaded automatically):

```bash
python backend/setup_dataset.py
```

Or run the two steps manually after placing files in `backend/dataset/parquet/` and `backend/dataset/docs/`:

```bash
python backend/database.py
python backend/inputpdf.py --ingest
```

### Start the Server

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

Open **`http://localhost:8000`** for the Lumen chat UI, or **`http://localhost:8000/docs`** for the interactive API docs.

---

## Environment Variables

Only **`GROQ_API_KEY`** is required. Everything else has working defaults in [backend/config.py](backend/config.py):

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `GROQ_API_KEY` | **Yes** | — | Groq API key for all LLM calls |
| `GROQ_BASE_URL` | No | `https://api.groq.com/openai/v1` | OpenAI-compatible API endpoint |
| `REFINER_LLM_MODEL` | No | `qwen/qwen3.8-27b` | Model used by the Refiner Agent |
| `GROQ_DATA_MODEL` | No | `openai/gpt-oss-120b` | Model used to generate DuckDB SQL |
| `RESPONSE_LLM_MODEL` | No | `openai/gpt-oss-20b` | Model used to write final answers |
| `GROQ_FAST_MODEL` | No | `openai/gpt-oss-20b` | Model used for fast SQL repair |
| `USE_LOCAL_EMBEDDINGS` | No | `true` | Use local offline embeddings (`false` requires Gemini key + `langchain-google-genai`) |
| `EMBEDDING_MODEL` | No | `BAAI/bge-small-en-v1.5` | Local FastEmbed model name |
| `GROQ_TIMEOUT_SECONDS` | No | `30` | Overall Groq client timeout |
| `REFINER_TIMEOUT_SECONDS` | No | `8` | Timeout for the Refiner step |
| `DATA_TIMEOUT_SECONDS` | No | `12` | Timeout for the SQL generation step |
| `RESPONSE_TIMEOUT_SECONDS` | No | `8` | Timeout for the Response step |
| `DATASET_URL` / `DATASET_DRIVE_URL` / `DATASET_DRIVE_ID` | No | GitHub Release URL | Override where `dataset.zip` is downloaded from |
| `CLOUDFLARE_TUNNEL_TOKEN` | No | — | Use a persistent custom Cloudflare Tunnel in Docker |

---

## API Usage

### Standard Request (`POST /api/query`)

```bash
curl -X POST http://localhost:8000/api/query \
     -H "Content-Type: application/json" \
     -d '{"query": "Which household had the highest average daily consumption in January 2013?"}'
```

### Streaming Request (`POST /api/query/stream`)

Returns Server-Sent Events (SSE) with status updates, streamed answer tokens, chart data, sources, SQL queries, and step timings.

### Health Check (`GET /api/health`)

Returns service status JSON.

---

## License

MIT License
