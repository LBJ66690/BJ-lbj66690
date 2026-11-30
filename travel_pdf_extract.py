"""Parse bounded public text PDFs in the configured local Python runtime."""
from io import BytesIO
import json
import sys

import pdfplumber

MAX_PAGES = 32
MAX_BLOCKS = 1500


def extract(data):
    blocks = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise ValueError("page_limit")
        for number, page in enumerate(pdf.pages, 1):
            def append(kind, text, **metadata):
                if text and len(blocks) < MAX_BLOCKS:
                    blocks.append({"block": len(blocks) + 1, "kind": kind, "text": text[:1000],
                                   "page": number, **metadata})

            for rownum, table in enumerate(page.extract_tables(), 1):
                for index, row in enumerate(table, 1):
                    cells = [" ".join((cell or "").split()) for cell in row]
                    append("table_row", " | ".join(cells) if any(cells) else "",
                           table=rownum, row=index, cells=cells)
            for line in (page.extract_text() or "").splitlines():
                append("paragraph", line.strip())
    return blocks


if __name__ == "__main__":
    payload = sys.stdin.buffer.read(5_000_001)
    if len(payload) > 5_000_000 or not payload.startswith(b"%PDF-"):
        raise SystemExit(2)
    result = extract(payload)
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
