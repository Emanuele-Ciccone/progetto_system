"""Doc-Agent: RAG over the PDF manuals indexed by `python -m app.ingest`."""
from functools import cache

from langchain_chroma import Chroma
from langchain_core.messages import SystemMessage

from app.config import CHROMA_DIR, get_embeddings

PROMPT = """You are a technical assistant for AROL capping machines.
Answer ONLY from the manual excerpts below. If they do not contain the answer, say so.
Cite pages like [manual.pdf p.12].

{context}"""


@cache
def vectorstore() -> Chroma:
    return Chroma(
        collection_name="manuals",
        persist_directory=str(CHROMA_DIR),
        embedding_function=get_embeddings(),
    )


def run(state, llm) -> dict:
    docs = vectorstore().similarity_search(state["messages"][-1].content, k=4)
    context = "\n\n".join(
        f"[{d.metadata['doc']} p.{d.metadata['page']}]\n{d.page_content}" for d in docs
    )
    reply = llm.invoke(
        [SystemMessage(PROMPT.format(context=context or "(no manual indexed)")), *state["messages"]]
    )
    sources = list({(d.metadata["doc"], d.metadata["page"]): None for d in docs})
    return {"messages": [reply], "sources": [{"doc": n, "page": p} for n, p in sources]}
