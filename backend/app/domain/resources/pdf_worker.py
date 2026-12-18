"""Isolated PDF text extraction. Run as a subprocess with CPU and memory limits set by the parent.

Usage: python -I pdf_worker.py <path> <max_pages>  (isolated mode: no access to the app's code or env)
Writes one JSON object to stdout: {"pages": [...], "meta": {...}} or {"error": code}.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def _meta(reader: Any) -> dict[str, str | None]:
    info = reader.metadata or {}

    def field(name: str) -> str | None:
        value = info.get(name)
        return str(value).strip() or None if value else None

    return {"title": field("/Title"), "author": field("/Author"), "created": field("/CreationDate")}


def main() -> None:
    path, max_pages = sys.argv[1], int(sys.argv[2])
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(path, strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            print(json.dumps({"error": "encrypted_pdf"}))
            return
        if len(reader.pages) > max_pages:
            print(json.dumps({"error": "too_many_pages", "pages": len(reader.pages)}))
            return
        pages = [(page.extract_text() or "") for page in reader.pages]
        meta = _meta(reader)
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        print(json.dumps({"error": "corrupt_file"}))
        return

    if sum(len(p.strip()) for p in pages) < 20:
        # pypdf found almost nothing; pdfplumber sometimes recovers text from unusual layouts.
        try:
            import pdfplumber

            with pdfplumber.open(path) as pdf:
                pages = [(p.extract_text() or "") for p in pdf.pages]
        except Exception:  # noqa: BLE001, S110 - fall through to the no-text check
            pass
    print(json.dumps({"pages": pages, "meta": meta}))


if __name__ == "__main__":
    main()
