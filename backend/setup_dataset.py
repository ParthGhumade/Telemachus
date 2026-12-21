import os
import subprocess
import sys
import zipfile
from pathlib import Path
from dotenv import load_dotenv

# Ensure backend directory is in python path
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.append(str(BACKEND_DIR))
sys.path.append(str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

from config import PARQUET_DIR, DOCS_DIR, CHROMA_PERSIST_DIR, DUCKDB_PATH
from database import init_db
from inputpdf import ingest

DEFAULT_DATASET_RELEASE_URL = (
    "https://github.com/ParthGhumade/Telemachus/releases/download/dataset-v1/dataset.zip"
)
DOC_EXTENSIONS = (".txt", ".md", ".pdf")


def download_from_url(url: str, dest_path: Path) -> bool:
    """
    Downloads dataset.zip directly from an HTTP(S) URL (e.g. GitHub Release asset)
    using curl with redirect following and failure detection.
    """
    print(f"[Dataset Setup] Downloading dataset archive from URL: {url}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
    try:
        subprocess.run(
            ["curl", "-fSL", "--retry", "3", "--retry-delay", "2", "-o", str(tmp_path), url],
            check=True,
        )
        if tmp_path.exists() and tmp_path.stat().st_size > 1000:
            tmp_path.replace(dest_path)
            size_mb = round(dest_path.stat().st_size / (1024 * 1024), 2)
            print(f"[Dataset Setup] Download complete: {dest_path} ({size_mb} MB)")
            return True
        print("[Dataset Setup] Warning: Downloaded file appears invalid or empty.")
        tmp_path.unlink(missing_ok=True)
        return False
    except Exception as e:
        print(f"[Dataset Setup] Error downloading from URL: {e}")
        tmp_path.unlink(missing_ok=True)
        return False


def download_from_drive(drive_url_or_id: str, dest_path: Path) -> bool:
    """
    Downloads dataset.zip from Google Drive using gdown.
    Supports either full sharing URL or direct file ID.
    """
    print(f"[Dataset Setup] Downloading dataset archive from Google Drive: {drive_url_or_id}")
    try:
        import gdown
        if "drive.google.com" in drive_url_or_id:
            output = gdown.download(url=drive_url_or_id, output=str(dest_path), quiet=False, fuzzy=True)
        else:
            url = f"https://drive.google.com/uc?id={drive_url_or_id}"
            output = gdown.download(url=url, output=str(dest_path), quiet=False, fuzzy=True)

        if output and dest_path.exists() and dest_path.stat().st_size > 1000:
            print(f"[Dataset Setup] Download complete: {dest_path} ({round(dest_path.stat().st_size / (1024*1024), 2)} MB)")
            return True
        else:
            print(f"[Dataset Setup] Warning: Downloaded file appears invalid or empty: {output}")
            return False
    except Exception as e:
        print(f"[Dataset Setup] Error downloading from Google Drive: {e}")
        return False


def extract_dataset_zip(zip_path: Path, target_base_dir: Path):
    """
    Unzips dataset.zip ensuring parquet files go into backend/dataset/parquet
    and text/markdown/pdf docs go into backend/dataset/docs.
    """
    print(f"[Dataset Setup] Extracting '{zip_path}' to '{target_base_dir}'...")
    target_parquet = target_base_dir / "parquet"
    target_docs = target_base_dir / "docs"
    target_parquet.mkdir(parents=True, exist_ok=True)
    target_docs.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            filename = Path(member.filename).name
            if not filename:
                continue
            lower = filename.lower()
            if lower.endswith(".parquet"):
                dest = target_parquet / filename
                with zf.open(member) as source, open(dest, "wb") as target:
                    target.write(source.read())
                print(f"[Dataset Setup] Extracted Parquet: {filename}")
            elif lower.endswith(DOC_EXTENSIONS):
                dest = target_docs / filename
                with zf.open(member) as source, open(dest, "wb") as target:
                    target.write(source.read())
                print(f"[Dataset Setup] Extracted Doc: {filename}")


def get_chroma_doc_count(chroma_dir: Path) -> int:
    """
    Returns the actual number of indexed vectors in ChromaDB collection 'langchain'.
    Prevents empty chroma.sqlite3 files from being treated as populated.
    """
    if not chroma_dir.exists() or not any(chroma_dir.glob("*.sqlite3")):
        return 0
    try:
        import chromadb
        client = chromadb.PersistentClient(path=str(chroma_dir))
        col = client.get_collection("langchain")
        return int(col.count())
    except Exception:
        return 0


def count_local_docs(docs_dir: Path) -> int:
    if not docs_dir.exists():
        return 0
    return sum(
        1 for p in docs_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in DOC_EXTENSIONS
    )


def setup_all(force: bool = False):
    print("=" * 70)
    print("TELEMACHUS DATASET SETUP & VECTOR INDEXING")
    print("=" * 70)

    parquet_dir = Path(PARQUET_DIR)
    docs_dir = Path(DOCS_DIR)

    # Check if dataset is already extracted and present
    has_parquet = parquet_dir.exists() and any(parquet_dir.glob("*.parquet"))
    local_doc_count = count_local_docs(docs_dir)
    has_docs = local_doc_count > 0

    if has_parquet and has_docs and not force:
        print(
            f"[Dataset Setup] Parquet datasets and {local_doc_count} document(s) "
            f"already present in '{parquet_dir.parent}'."
        )
    else:
        # Locate or download dataset.zip (ignore Docker auto-created empty directories)
        candidate_zips = [
            PROJECT_ROOT / "dataset.zip",
            BACKEND_DIR / "dataset.zip",
            Path("/app/dataset.zip"),
            Path("dataset.zip"),
        ]
        existing_zip = next(
            (z for z in candidate_zips if z.is_file() and z.stat().st_size > 1000),
            None,
        )

        if not existing_zip:
            dest_zip = PROJECT_ROOT / "dataset.zip"
            if dest_zip.is_dir():
                # Avoid colliding with an empty directory created by Docker bind-mount
                dest_zip = Path("/tmp/dataset.zip")
            direct_url = os.getenv("DATASET_URL", "").strip()
            drive_target = (os.getenv("DATASET_DRIVE_URL") or os.getenv("DATASET_DRIVE_ID") or "").strip()
            if direct_url:
                if download_from_url(direct_url, dest_zip):
                    existing_zip = dest_zip
            elif drive_target:
                if download_from_drive(drive_target, dest_zip):
                    existing_zip = dest_zip
            elif DEFAULT_DATASET_RELEASE_URL:
                if download_from_url(DEFAULT_DATASET_RELEASE_URL, dest_zip):
                    existing_zip = dest_zip
            else:
                print("[Dataset Setup] Note: No dataset.zip found locally and no download URL configured.")

        if existing_zip:
            extract_dataset_zip(existing_zip, parquet_dir.parent)
        else:
            print("[Dataset Setup] Proceeding with existing local files if available...")

    # Step 1: Initialize DuckDB views
    print("\n[Step 1/2] Initializing DuckDB Views...")
    try:
        init_db()
    except Exception as e:
        print(f"[Dataset Setup] Warning initializing DuckDB: {e}")

    # Step 2: Index text/pdf documents into ChromaDB (verify actual vector count > 0)
    chroma_dir = Path(CHROMA_PERSIST_DIR)
    chroma_count = get_chroma_doc_count(chroma_dir)
    if chroma_count > 0 and not force:
        print(
            f"\n[Step 2/2] ChromaDB vector store populated with {chroma_count} chunk(s) "
            f"at '{chroma_dir}'. Skipping re-indexing."
        )
    else:
        print(
            f"\n[Step 2/2] ChromaDB has {chroma_count} indexed chunk(s). "
            "Ingesting and vectorizing documents into ChromaDB..."
        )
        try:
            ingest()
        except Exception as e:
            print(f"[Dataset Setup] Warning indexing ChromaDB: {e}")

    print("\n[Dataset Setup] Dataset initialization and indexing complete!")
    print("=" * 70)


if __name__ == "__main__":
    force_run = "--force" in sys.argv
    setup_all(force=force_run)
