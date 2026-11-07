import os
from pathlib import Path

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
MANUALS_DIR = DATA_DIR / "manuals"
CHROMA_DIR = DATA_DIR / "chroma"
TELEMETRY_CSV = DATA_DIR / "telemetry" / "telemetry.csv"


def get_llm():
    return init_chat_model(os.getenv("LLM_MODEL", "ollama:qwen3.5:9b"), temperature=0)


def get_embeddings():
    return init_embeddings(os.getenv("EMBED_MODEL", "ollama:nomic-embed-text"))
