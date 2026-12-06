import re
from dataclasses import dataclass


@dataclass
class TextChunk:
    index: int
    content: str
    token_count: int
    heading: str | None = None


def estimate_tokens(text: str) -> int:
    return max(1, len(text.split()))


def chunk_document(
    text: str,
    max_tokens: int = 350,
    overlap_tokens: int = 50,
) -> list[TextChunk]:
    """Split Markdown/plain text into heading-aware semantic chunks with token overlap."""
    if not text or not text.strip():
        return []

    sections = re.split(r"(?m)^(?=#{1,3}\s+)", text.strip())
    chunks: list[TextChunk] = []
    chunk_idx = 0

    for section in sections:
        section = section.strip()
        if not section:
            continue

        lines = section.splitlines()
        heading = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else None
        words = section.split()

        if len(words) <= max_tokens:
            chunks.append(
                TextChunk(
                    index=chunk_idx,
                    content=section,
                    token_count=len(words),
                    heading=heading,
                )
            )
            chunk_idx += 1
            continue

        step = max(1, max_tokens - overlap_tokens)
        for start in range(0, len(words), step):
            window = words[start : start + max_tokens]
            if not window:
                break
            body = " ".join(window)
            chunks.append(
                TextChunk(
                    index=chunk_idx,
                    content=body,
                    token_count=len(window),
                    heading=heading,
                )
            )
            chunk_idx += 1
            if start + max_tokens >= len(words):
                break

    return chunks
