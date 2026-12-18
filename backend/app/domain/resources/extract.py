"""Text extraction per format. All input is untrusted.

Output is a list of `Unit`s (one per PDF page, or one for the whole document) whose text uses Markdown-style
`#` headings where the source has headings, which the segmenter uses to build heading paths.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import resource as rlimit
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.core.config import get_settings

PDF_WORKER = Path(__file__).with_name("pdf_worker.py")


class ExtractionError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class Unit:
    text: str
    page: int | None = None


@dataclass
class Extracted:
    units: list[Unit]
    title: str | None = None
    author: str | None = None
    published_at: date | None = None
    site_name: str | None = None
    description: str | None = None
    page_count: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------------------------------- PDF


def _limit_child() -> None:  # pragma: no cover - runs in the child process
    s = get_settings()
    memory = s.parser_memory_limit_mb * 1024 * 1024
    rlimit.setrlimit(rlimit.RLIMIT_AS, (memory, memory))
    cpu = s.parser_timeout_seconds
    rlimit.setrlimit(rlimit.RLIMIT_CPU, (cpu, cpu + 5))


async def extract_pdf(data: bytes) -> Extracted:
    s = get_settings()
    with tempfile.NamedTemporaryFile(suffix=".pdf") as handle:
        handle.write(data)
        handle.flush()
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(PDF_WORKER),
            handle.name,
            str(s.pdf_max_pages),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            preexec_fn=_limit_child,
            env={"PATH": os.environ.get("PATH", "")},
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=s.parser_timeout_seconds)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise ExtractionError("parser_timeout", "The PDF took too long to read.") from exc
    if proc.returncode != 0 or not stdout:
        raise ExtractionError("corrupt_file", "The PDF could not be read. It may be damaged or too complex.")
    result = json.loads(stdout)
    if error := result.get("error"):
        messages = {
            "encrypted_pdf": "The PDF is password-protected.",
            "too_many_pages": f"The PDF has more than {s.pdf_max_pages} pages.",
            "corrupt_file": "The PDF could not be read. It may be damaged.",
        }
        raise ExtractionError(error, messages.get(error, "The PDF could not be read."))
    pages: list[str] = result["pages"]
    if sum(len(p.strip()) for p in pages) < 20:
        raise ExtractionError(
            "no_text_layer",
            "This PDF has no selectable text (it may be scanned). Text recognition is not supported yet.",
        )
    meta = result.get("meta") or {}
    return Extracted(
        units=[Unit(text=p, page=i + 1) for i, p in enumerate(pages)],
        title=meta.get("title"),
        author=meta.get("author"),
        published_at=_pdf_date(meta.get("created")),
        page_count=len(pages),
    )


def _pdf_date(value: str | None) -> date | None:
    if not value:
        return None
    match = re.search(r"(\d{4})(\d{2})(\d{2})", value)
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------------- DOCX


def extract_docx(data: bytes) -> Extracted:
    import docx
    from docx.text.paragraph import Paragraph

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith(".xml") or name.endswith(".rels"):
                head = archive.read(name)[:4096]
                if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
                    raise ExtractionError("unsafe_document", "The document contains disallowed XML constructs.")
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("corrupt_file", "The document could not be read. It may be damaged.") from exc

    lines: list[str] = []
    for block in document.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(block, document)
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name if paragraph.style is not None else "") or ""
            level = _heading_level(style)
            lines.append(f"{'#' * level} {text}" if level else text)
        elif tag == "tbl":
            table = docx.table.Table(block, document)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
    props = document.core_properties
    published = props.created.date() if isinstance(props.created, datetime) else None
    return Extracted(
        units=[Unit(text="\n\n".join(lines))],
        title=(props.title or "").strip() or None,
        author=(props.author or "").strip() or None,
        published_at=published,
    )


def _heading_level(style: str) -> int:
    if style == "Title":
        return 1
    match = re.match(r"Heading (\d)", style)
    return min(int(match[1]), 6) if match else 0


# ---------------------------------------------------------------------------------------------- text


def decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        from charset_normalizer import from_bytes

        best = from_bytes(data).best()
        if best is None:
            raise ExtractionError("unsupported_encoding", "The text encoding could not be detected.") from None
        return str(best)


def extract_text(data: bytes) -> Extracted:
    return Extracted(units=[Unit(text=decode_text(data))])


# ---------------------------------------------------------------------------------------------- HTML

_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])", re.I)


def strip_hidden_html(html: str) -> str:
    """Remove visually hidden elements, a common place for prompt-injection text."""
    import lxml.html  # type: ignore[import-untyped]

    try:
        tree = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return html
    for element in list(tree.iter()):
        if not isinstance(element.tag, str):
            continue
        if (
            element.get("hidden") is not None
            or element.get("aria-hidden") == "true"
            or _HIDDEN_STYLE.search(element.get("style") or "")
            or element.tag in {"script", "style", "noscript", "template", "iframe", "object", "embed"}
        ):
            element.drop_tree()
    return str(lxml.html.tostring(tree, encoding="unicode"))


def extract_html(html: str, url: str | None = None) -> Extracted:
    import trafilatura
    from trafilatura.metadata import extract_metadata

    visible = strip_hidden_html(html)
    text = trafilatura.extract(
        visible,
        url=url,
        include_comments=False,
        include_tables=True,
        include_links=False,
        include_images=False,
        output_format="markdown",
        favor_precision=True,
    )
    if not text or len(text.strip()) < 40:
        raise ExtractionError("no_main_content", "No readable article text was found on this page.")
    meta = extract_metadata(html, default_url=url)
    published = None
    if meta is not None and meta.date:
        try:
            published = date.fromisoformat(str(meta.date)[:10])
        except ValueError:
            published = None
    return Extracted(
        units=[Unit(text=text)],
        title=(meta.title if meta else None) or None,
        author=(meta.author if meta else None) or None,
        published_at=published,
        site_name=(meta.sitename if meta else None) or None,
        description=(meta.description if meta else None) or None,
    )
