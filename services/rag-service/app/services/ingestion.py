"""Text extraction (magic bytes) and chunking. Pure functions, no I/O beyond the bytes given."""

import io
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core import errors

CHUNK_SIZE = 900
CHUNK_OVERLAP = 150


def extract_text(data: bytes) -> tuple[str, str]:
    """Returns (text, kind) where kind is "pdf" or "text". Raises 415 for anything else."""
    if data.startswith(b"%PDF-"):
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages]
        except (PdfReadError, ValueError, KeyError, TypeError) as e:
            raise errors.unsupported_media_type() from e
        return normalise("\n\n".join(pages)), "pdf"
    if b"\x00" in data[:8192]:
        raise errors.unsupported_media_type()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise errors.unsupported_media_type() from e
    return normalise(text), "text"


def normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _units(text: str, size: int) -> list[str]:
    """Paragraphs; paragraphs longer than `size` are split into sentences, then hard-split."""
    units: list[str] = []
    for para in (p.strip() for p in text.split("\n\n")):
        if not para:
            continue
        if len(para) <= size:
            units.append(para)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", para):
            while len(sentence) > size:
                units.append(sentence[:size])
                sentence = sentence[size:]
            if sentence:
                units.append(sentence)
    return units


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Greedy packing of paragraphs/sentences into ~size chars, carrying ~overlap chars of context forward."""
    chunks: list[str] = []
    current = ""
    for unit in _units(text, size):
        candidate = f"{current}\n\n{unit}" if current else unit
        if len(candidate) <= size or not current:
            current = candidate
            continue
        chunks.append(current)
        tail = current[-overlap:]
        cut = tail.find(" ")
        tail = tail[cut + 1 :] if 0 <= cut < len(tail) - 1 else tail
        current = f"{tail}\n\n{unit}" if len(tail) + len(unit) + 2 <= size else unit
    if current:
        chunks.append(current)
    return chunks
