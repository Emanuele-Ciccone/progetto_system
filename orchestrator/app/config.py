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
SUMMARIES = DATA_DIR / "summaries.json"  # written by app.summarize

def get_llm():
    # reasoning=False: no thinking (faster; no <think> text streamed to the user)
    model = os.getenv("LLM_MODEL", "ollama:gemma4:12b")
    extra = {"num_ctx": LLM_NUM_CTX} if model.startswith("ollama:") else {}
    return init_chat_model(model, temperature=0, reasoning=False, **extra)


# Context reserved by Ollama for each model. The Mac GPU can use 17.8 GB: gemma4 + qwen3.5 + embedder at the default
# 16384 tokens do not fit, and Ollama unloaded and reloaded a model at every question (13 s instead of ~6.6 s,
# RESULTS.md section 31). The pick prompt is the manual index (~3000 tokens), a chunk is ~400 tokens.
PICK_NUM_CTX = int(os.getenv("PICK_NUM_CTX", 6144))
# the longest prompt is the page list of 17478, ~12300 tokens (RESULTS.md section 65); answers stay under 8500.
# With two models 16384 pushed the Mac into swap (section 32): now there is one.
# Ollama silently cuts a prompt longer than this: raise it if the contexts grow.
LLM_NUM_CTX = int(os.getenv("LLM_NUM_CTX", 16384))
EMBED_NUM_CTX = int(os.getenv("EMBED_NUM_CTX", 2048))


def get_pick_llm():
    """Model that picks the manual sections. Default: the answer model itself, one model in memory.
    qwen3.5:9b as a second model got "Come spengo la macchina?" right (gemma4 reads it as "turn on"), but with both
    loaded the Mac had 10% free memory and gemma4 alone is faster (median 4.0 s against 5.6 s), with the same 48/50
    answers and far better on colloquial paraphrases (0.92 against 0.67) (RESULTS.md sections 31 and 34)."""
    model = os.getenv("PICK_MODEL") or os.getenv("LLM_MODEL", "ollama:gemma4:12b")
    # same model as the answers: same context, or Ollama reloads it with the other size at every call
    same = model == os.getenv("LLM_MODEL", "ollama:gemma4:12b")
    extra = {"num_ctx": LLM_NUM_CTX if same else PICK_NUM_CTX} if model.startswith("ollama:") else {}
    return init_chat_model(model, temperature=0, reasoning=False, **extra)


def get_embeddings():
    extra = {"num_ctx": EMBED_NUM_CTX} if EMBED_MODEL.startswith("ollama:") else {}
    return init_embeddings(EMBED_MODEL, **extra)
