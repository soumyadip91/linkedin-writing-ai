"""Value types passed between the DNA pipeline stages."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.domain.dna.stylometry import SampleFeatures
from app.domain.dna.text import Span, locate


@dataclass
class SampleInput:
    id: uuid.UUID
    title: str
    body: str
    spans: list[Span]
    content_type: str
    topic: str | None
    written_at: date | None
    own: str
    features: SampleFeatures
    label: str = ""  # short id ("S1") used in prompts instead of the UUID

    def evidence(self, quote: str, *, min_chars: int | None = None) -> dict[str, Any] | None:
        """A validated evidence item for `quote`, or None if it is not the user's own text in this sample."""
        found = (
            locate(self.body, quote, self.spans)
            if min_chars is None
            else locate(self.body, quote, self.spans, min_chars=min_chars)
        )
        if found is None:
            return None
        start, end = found
        return {
            "example_id": str(self.id),
            "kind": "quote",
            "quote": self.body[start:end],
            "char_start": start,
            "char_end": end,
        }


@dataclass
class Observation:
    layer: str
    key: str
    statement: str
    classification: str
    confidence: str
    support_count: int
    sample_count: int
    source: str  # stylometry | llm
    evidence: list[dict[str, Any]]
    metrics: dict[str, Any] | None = None
    applies_to: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "key": self.key,
            "statement": self.statement,
            "classification": self.classification,
            "confidence": self.confidence,
            "support_count": self.support_count,
            "sample_count": self.sample_count,
            "source": self.source,
            "evidence": self.evidence,
            "metrics": self.metrics,
            "applies_to": self.applies_to,
        }
