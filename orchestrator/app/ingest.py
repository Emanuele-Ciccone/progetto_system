"""Index every PDF in data/manuals into Chroma. Run: uv run python -m app.ingest"""
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.agents.doc import vectorstore
from app.config import MANUALS_DIR


def main() -> None:
    pages = []
    for pdf in sorted(MANUALS_DIR.glob("*.pdf")):
        for page in PyPDFLoader(str(pdf)).load():
            page.metadata = {"doc": pdf.name, "page": page.metadata["page"] + 1}
            pages.append(page)
    if not pages:
        raise SystemExit(f"No PDF in {MANUALS_DIR}")

    chunks = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200).split_documents(pages)
    vs = vectorstore()
    vs.reset_collection()  # full rebuild, no duplicates
    vs.add_documents(chunks)
    print(f"Indexed {len(chunks)} chunks from {len(pages)} pages")


if __name__ == "__main__":
    main()
