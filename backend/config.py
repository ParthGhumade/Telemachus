import os
from pathlib import Path
from dotenv import load_dotenv

# Paths — all resolved cleanly relative to project root
PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent

# Load environment variables explicitly from project root or backend
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

# Resolve API keys
GEMINI_API_KEY = os.getenv("gemini_api_key") or os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("groq_api_key") or os.getenv("GROQ_API_KEY")
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
GROQ_DATA_MODEL = os.getenv("GROQ_DATA_MODEL", "openai/gpt-oss-120b")
GROQ_TIMEOUT_SECONDS = float(os.getenv("GROQ_TIMEOUT_SECONDS", "30"))
REFINER_TIMEOUT_SECONDS = float(os.getenv("REFINER_TIMEOUT_SECONDS", "8"))
DATA_TIMEOUT_SECONDS = float(os.getenv("DATA_TIMEOUT_SECONDS", "12"))
RESPONSE_TIMEOUT_SECONDS = float(os.getenv("RESPONSE_TIMEOUT_SECONDS", "8"))

def require_api_key():
    """Validates that a primary LLM API key (Groq or Gemini) is present."""
    key = (
        os.getenv("groq_api_key")
        or os.getenv("GROQ_API_KEY")
        or os.getenv("gemini_api_key")
        or os.getenv("GOOGLE_API_KEY")
        or os.getenv("GEMINI_API_KEY")
    )
    if not key or key.startswith("PASTE_") or key.startswith("your_"):
        raise ValueError(
            "No API key found. Please set 'groq_api_key' (or 'gemini_api_key') in your .env file."
        )
    return key

# Model Configurations (3 separate Groq models to unlock 3x 8K TPM / 200K TPD quotas; Gemini kept for existing ChromaDB embeddings)
REFINER_LLM_MODEL = os.getenv("REFINER_LLM_MODEL", "qwen/qwen3.8-27b")
DATA_LLM_MODEL = os.getenv("GROQ_DATA_MODEL", "openai/gpt-oss-120b")
RESPONSE_LLM_MODEL = os.getenv("RESPONSE_LLM_MODEL", "openai/gpt-oss-20b")
FAST_LLM_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
LLM_MODEL = os.getenv("GROQ_DATA_MODEL", "openai/gpt-oss-120b")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
USE_LOCAL_EMBEDDINGS = os.getenv("USE_LOCAL_EMBEDDINGS", "true").lower() in ("1", "true", "yes")


# Auto-locate DOCS_DIR
default_docs = BACKEND_DIR / "dataset" / "docs"
if not default_docs.exists():
    default_docs = PROJECT_ROOT / "dataset" / "docs"
DOCS_DIR = Path(os.getenv("DOCS_DIR", str(default_docs)))

# Auto-locate PARQUET_DIR
default_parquet = BACKEND_DIR / "dataset" / "parquet"
if not default_parquet.exists():
    default_parquet = PROJECT_ROOT / "dataset" / "parquet"
PARQUET_DIR = Path(os.getenv("PARQUET_DIR", str(default_parquet)))

# Storage / Database Paths (absolute paths prevent working-directory fragmentation)
default_chroma = PROJECT_ROOT / "db" / "chroma_db_gemini"
CHROMA_PERSIST_DIR = Path(os.getenv("CHROMA_PERSIST_DIR", str(default_chroma)))

default_duckdb = BACKEND_DIR / "telemachus.duckdb"
DUCKDB_PATH = Path(os.getenv("DUCKDB_PATH", str(default_duckdb)))

# Dataset Timeline
DATASET_START_DATE = "2011-11-23"
DATASET_END_DATE = "2014-02-28"

