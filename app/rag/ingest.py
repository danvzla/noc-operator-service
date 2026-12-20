"""Split runbooks into sections, embed them, and store them in pgvector."""
import pathlib
import re
import sys

from openai import OpenAI

from app.config import EMBED_MODEL, OPENAI_API_KEY
from app.db import pool

RUNBOOK_DIR = pathlib.Path("data/runbooks")
MAX_CHARS = 1800   # longer sections are split into pieces of about this size
OVERLAP = 250      # characters shared between consecutive pieces


def split_sections(text: str) -> list[tuple[str, str]]:
    """Split Markdown by headings into (section title, body) pairs."""
    sections, title, buf = [], "Introduction", []
    for line in text.splitlines():
        if re.match(r"^#{1,4} ", line):
            if "\n".join(buf).strip():
                sections.append((title, "\n".join(buf).strip()))
            title, buf = line.lstrip("#").strip(), []
        else:
            buf.append(line)
    if "\n".join(buf).strip():
        sections.append((title, "\n".join(buf).strip()))
    return sections


def split_long(body: str) -> list[str]:
    if len(body) <= MAX_CHARS:
        return [body]
    parts, start = [], 0
    while start < len(body):
        parts.append(body[start:start + MAX_CHARS])
        start += MAX_CHARS - OVERLAP
    return parts


def to_vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in values) + "]"


def main() -> None:
    client = OpenAI(api_key=OPENAI_API_KEY)
    files = sorted(RUNBOOK_DIR.glob("*.md"))
    if not files:
        sys.exit("No runbooks found in data/runbooks")
    total = 0
    for path in files:
        doc_id = path.stem
        text = path.read_text(encoding="utf-8")
        title = text.strip().splitlines()[0].lstrip("#").strip() if text.strip() else doc_id
        chunks = [(sec, part) for sec, body in split_sections(text) for part in split_long(body)]
        # Embed the runbook title + section name with the text, for better matching.
        inputs = [f"{title} | {sec}\n{part}" for sec, part in chunks]
        resp = client.embeddings.create(model=EMBED_MODEL, input=inputs)
        vectors = [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]
        with pool.connection() as conn:
            conn.execute(
                "INSERT INTO documents (id, title, source_path, version) VALUES (%s, %s, %s, '1') "
                "ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, source_path = EXCLUDED.source_path",
                (doc_id, title, str(path)),
            )
            conn.execute("DELETE FROM chunks WHERE doc_id = %s", (doc_id,))
            for (sec, part), vec in zip(chunks, vectors):
                conn.execute(
                    "INSERT INTO chunks (doc_id, section, content, embedding) VALUES (%s, %s, %s, %s::vector)",
                    (doc_id, sec, part, to_vector_literal(vec)),
                )
        print(f"{doc_id}: {len(chunks)} chunks")
        total += len(chunks)
    print(f"TOTAL chunks: {total}")
    pool.close()


if __name__ == "__main__":
    main()
