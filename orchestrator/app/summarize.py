"""Write data/summaries.json: for every page of every manual, the questions it answers in everyday words.

Run once after app.ingest: uv run python -m app.summarize (about 20 minutes with gemma4:12b, resumable).
The LLM reads the list to choose the pages of a question (RESULTS.md section 65).
"""
import json

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.documentation import manual_sections, vectorstore
from app.config import SUMMARIES, get_llm

PROMPT = """You write a search index for the manual of a capping machine (it puts caps on bottles).
For the passage below write 4 short lines, each a question or a problem an operator or a technician would say when this
passage is the answer. Use simple everyday English, as a person would speak, not the words of the manual. Include the
problem or symptom when the passage is a fault table. Use only what the passage says. Lines only, no numbering, no
introduction. If the passage has no useful content write NONE."""


def main() -> None:
    done = json.loads(SUMMARIES.read_text()) if SUMMARIES.exists() else {}
    llm = get_llm()
    for serial in sorted({m["serial"] for m in vectorstore().get(include=["metadatas"])["metadatas"]}):
        pages = {}
        for d in manual_sections(serial)[1]:
            # the one-row chunks of the lubrication list repeat their page
            if len(d.page_content) >= 60 and not d.page_content.startswith("Lubrication point list:"):
                pages.setdefault(str(d.metadata["page"]), []).append(d.page_content)
        written = done.setdefault(serial, {})
        for page, texts in pages.items():
            if page in written:
                continue
            lines = []
            for text in texts:
                reply = llm.invoke([SystemMessage(PROMPT), HumanMessage(text)]).content
                lines += [l.strip() for l in reply.splitlines() if l.strip() and l.strip() != "NONE"]
            written[page] = lines
            if len(written) % 20 == 0:
                SUMMARIES.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        SUMMARIES.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(serial, len(written), "pages", flush=True)


if __name__ == "__main__":
    main()
