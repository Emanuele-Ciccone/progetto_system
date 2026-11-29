"""Find candidate pages for eval/retrieval.json by keyword (independent of the embedding search).

Run from orchestrator/:  PYTHONPATH=. uv run python eval/find_pages.py 17478 "air pressure" [more words...]
Prints the PDF page numbers whose text contains ALL the words (regex, case-insensitive),
with the first matching line. Candidates only: open the PDF and read the page before using it.
"""
import re
import sys

from pypdf import PdfReader

from app.config import MANUALS_DIR

serial, *words = sys.argv[1:]
pdf = next(MANUALS_DIR.glob(f"{serial}_*.pdf"))
for i, page in enumerate(PdfReader(pdf).pages, 1):
    text = page.extract_text() or ""
    if all(re.search(w, text, re.I) for w in words):
        line = next((l for l in text.splitlines() if re.search(words[0], l, re.I)), "")
        print(i, "|", line.strip()[:90])
