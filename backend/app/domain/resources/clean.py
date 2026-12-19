"""Normalisation applied to every extracted text before it is stored, searched or shown to a model."""

from __future__ import annotations

import re
import unicodedata

# Zero-width characters, bidi controls and other invisible formatting: used to hide instructions or to
# disguise text. Removed entirely.
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad\u180e\U000e0000-\U000e007f]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_SPACES = re.compile("[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HTML_COMMENT.sub("", text)
    text = _INVISIBLE.sub("", text)
    text = _CONTROL.sub("", text)
    # Re-join words hyphenated across line breaks (common in PDFs).
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return _MANY_NEWLINES.sub("\n\n", text).strip()


def estimate_tokens(text: str) -> int:
    """Provider-neutral estimate (about 4 characters or 0.75 words per token for English prose)."""
    if not text:
        return 0
    return max(len(text) // 4, int(len(text.split()) * 1.33))
