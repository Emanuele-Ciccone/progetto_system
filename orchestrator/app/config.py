import os
from pathlib import Path

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings

TODAY = "2026-08-05"  # data dictionary: telemetry ends 2026-08-04 23:00

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "arol.db"
CHROMA_DIR = DATA_DIR / "chroma"
DATASET_DIR = Path(os.getenv("DATASET_DIR", ROOT / "Project-Q2-DataBase"))
MANUALS_DIR = DATASET_DIR / "manuals"
EMBED_MODEL = os.getenv("EMBED_MODEL", "ollama:qwen3-embedding:0.6b")
MEMORY_DB = DATA_DIR / "memory.db"

def get_llm():
    # reasoning=False: no thinking (faster; no <think> text streamed to the user)
    return init_chat_model(os.getenv("LLM_MODEL", "ollama:gemma4:12b"), temperature=0, reasoning=False)


def get_embeddings():
    return init_embeddings(EMBED_MODEL)
