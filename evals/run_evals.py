"""Retrieval evals: Recall@5, Hit@1 and MRR at runbook level against the golden set."""
import datetime
import json
import pathlib
import sys

from app.db import pool
from app.rag.search import hybrid_search

GOLDEN = pathlib.Path("evals/golden.jsonl")
RESULTS = pathlib.Path("evals/results.json")
K = 5


def main() -> None:
    items = [json.loads(line) for line in GOLDEN.read_text().splitlines() if line.strip()]
    hit1 = hitk = 0
    rr_total = 0.0
    not_top1 = []
    for item in items:
        docs = [row["doc_id"] for row in hybrid_search(item["q"], K)]
        rank = docs.index(item["doc"]) + 1 if item["doc"] in docs else None
        if rank:
            hitk += 1
            rr_total += 1 / rank
        if rank == 1:
            hit1 += 1
        else:
            not_top1.append({"id": item["id"], "expected": item["doc"], "rank": rank,
                             "top1": docs[0] if docs else None, "q": item["q"]})
    n = len(items)
    summary = {
        "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "questions": n, "k": K,
        "recall_at_5": round(hitk / n, 3),
        "hit_at_1": round(hit1 / n, 3),
        "mrr": round(rr_total / n, 3),
    }
    print(f"Questions: {n}")
    print(f"Recall@{K}: {summary['recall_at_5']:.3f}   Hit@1: {summary['hit_at_1']:.3f}   MRR: {summary['mrr']:.3f}")
    print("Not ranked #1:")
    for m in not_top1:
        print(f"  {m['id']}: expected {m['expected']}, rank {m['rank'] or '>5'}, top1 was {m['top1']}")
    RESULTS.write_text(json.dumps({"summary": summary, "not_top1": not_top1}, indent=2))
    pool.close()
    # Optional quality gate for CI later: python -m evals.run_evals 0.9
    if len(sys.argv) > 1 and summary["recall_at_5"] < float(sys.argv[1]):
        sys.exit(f"FAIL: Recall@{K} below {sys.argv[1]}")


if __name__ == "__main__":
    main()
