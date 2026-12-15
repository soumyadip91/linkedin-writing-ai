"""Shared helpers for resource tests: deterministic embeddings, sample files and a job runner."""

from __future__ import annotations

import hashlib
import io
import math
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import select

from app.core.db import get_sessionmaker, system_session
from app.domain.resources import pipeline  # noqa: F401 - registers the resource job handlers
from app.models import BackgroundJob
from app.models.resources import EMBEDDING_DIMENSIONS
from app.workers.runner import execute_job

_WORD = re.compile(r"[a-z0-9]+")


@dataclass
class FakeEmbeddings:
    """Deterministic bag-of-words hashing embedder. Texts sharing words have similar vectors.

    It is a test double for the provider interface, never used outside tests (registration is refused in
    production), and it uses the real model id so that metering prices apply.
    """

    name: str = "voyage"
    model_id: str = "voyage-4"
    dimensions: int = EMBEDDING_DIMENSIONS
    last_usage_tokens: int = 0
    calls: list[tuple[int, str]] = field(default_factory=list)

    def vector(self, text: str) -> list[float]:
        v = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            h = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big")
            v[h % self.dimensions] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed(self, texts: list[str], input_type: Literal["document", "query"]) -> list[list[float]]:
        self.calls.append((len(texts), input_type))
        self.last_usage_tokens = sum(len(t) // 4 for t in texts)
        return [self.vector(t) for t in texts]

    async def rerank(self, query: str, documents: list[str], top_k: int) -> list[tuple[int, float]]:
        raise NotImplementedError


def make_pdf(pages: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("Quarterly Market Report")
    c.setAuthor("Research Team")
    for page in pages:
        y = 800
        for line in page.split("\n"):
            c.drawString(50, y, line)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


def make_blank_pdf() -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(10, 10, 100, 100)
    c.showPage()
    c.save()
    return buf.getvalue()


def make_docx(paragraphs: list[tuple[str, str]]) -> bytes:
    """paragraphs: (style, text) with style 'Heading 1', 'Heading 2' or 'Normal'."""
    import docx

    document = docx.Document()
    for style, text in paragraphs:
        document.add_paragraph(text, style=style)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def make_zip(entries: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


LONG_ARTICLE = "\n\n".join(
    [
        "# Pricing strategy for B2B software",
        "## Value-based pricing",
        " ".join(
            f"Value-based pricing anchors the price on measurable customer outcomes, sentence {i}." for i in range(40)
        ),
        "## Usage-based pricing",
        " ".join(
            f"Usage-based pricing charges customers per unit of consumption such as API calls, sentence {i}."
            for i in range(40)
        ),
        "## Hiring engineers",
        " ".join(f"Hiring senior engineers requires a structured interview loop, sentence {i}." for i in range(40)),
    ]
)


async def run_jobs(limit: int = 10) -> list[tuple[str, str]]:
    """Execute pending jobs in creation order (including jobs that jobs create) until none are left.

    Retries are not run: their backoff is covered by the job runner tests.
    """
    done: list[tuple[str, str]] = []
    for _ in range(limit):
        async with system_session() as session:
            job = await session.scalar(
                select(BackgroundJob)
                .where(BackgroundJob.status == "pending")
                .order_by(BackgroundJob.created_at)
                .limit(1)
            )
            if job is None:
                return done
            job_id, job_type = job.id, job.type
        status = await execute_job(job_id, get_sessionmaker())
        done.append((job_type, status))
    return done


def new_id() -> uuid.UUID:
    return uuid.uuid4()
