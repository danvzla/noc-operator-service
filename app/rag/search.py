"""Hybrid retrieval: pgvector similarity + Postgres full-text, fused with RRF."""
from openai import OpenAI

from app.config import EMBED_MODEL, OPENAI_API_KEY
from app.db import pool
from app.rag.ingest import to_vector_literal

_client = OpenAI(api_key=OPENAI_API_KEY)

# Each CTE ranks up to 20 candidates; RRF adds 1/(60 + rank) from each list.
HYBRID_SQL = """
WITH v AS (
  SELECT id, row_number() OVER (ORDER BY embedding <=> %(qvec)s::vector) AS r
  FROM chunks
  ORDER BY r
  LIMIT 20
),
kw AS (
  SELECT id, row_number() OVER (
           ORDER BY ts_rank(tsv, to_tsquery('english',
             replace(plainto_tsquery('english', %(q)s)::text, '&', '|'))) DESC) AS r
  FROM chunks
  WHERE tsv @@ to_tsquery('english', replace(plainto_tsquery('english', %(q)s)::text, '&', '|'))
  ORDER BY r
  LIMIT 20
),
fused AS (
  SELECT id, SUM(1.0 / (60 + r))::float AS score
  FROM (SELECT * FROM v UNION ALL SELECT * FROM kw) u
  GROUP BY id
)
SELECT c.id AS chunk_id, c.doc_id, c.section, left(c.content, 200) AS preview, f.score
FROM fused f JOIN chunks c ON c.id = f.id
ORDER BY f.score DESC
LIMIT %(top_k)s
"""


def embed_query(text: str) -> str:
    resp = _client.embeddings.create(model=EMBED_MODEL, input=[text])
    return to_vector_literal(resp.data[0].embedding)


def hybrid_search(query: str, top_k: int = 5) -> list[dict]:
    params = {"q": query, "qvec": embed_query(query), "top_k": top_k}
    with pool.connection() as conn:
        return conn.execute(HYBRID_SQL, params).fetchall()
