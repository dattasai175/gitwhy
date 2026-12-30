"""Self-benchmark on any repo, no labelling needed.

For each sampled commit, use its subject line as the question and hide all commit
messages: retrieval has to find that commit from file names and changed lines alone.
"""

from __future__ import annotations

import random

from .agent import retrieve
from .index import CODE_COLUMNS, Index


def evaluate(index: Index, sample: int = 200, seed: int = 0) -> dict:
    rows = index.db.execute(
        "SELECT hash, subject FROM commits WHERE length(diff) > 0 AND length(subject) >= 15 ORDER BY hash"
    ).fetchall()
    rows = random.Random(seed).sample(rows, min(sample, len(rows)))
    report = {"queries": len(rows), "commits": index.count(), "systems": {}}
    for name, rewrite in (("bm25", False), ("bm25+rewrite loop", True)):
        ranks = []
        for row in rows:
            found = retrieve(index, row["subject"], limit=10, columns=CODE_COLUMNS, rewrite=rewrite)[0]
            ranks.append(next((i for i, r in enumerate(found, 1) if r["hash"] == row["hash"]), 0))
        n = max(len(ranks), 1)
        report["systems"][name] = {
            "recall@1": sum(r == 1 for r in ranks) / n,
            "recall@5": sum(0 < r <= 5 for r in ranks) / n,
            "recall@10": sum(r > 0 for r in ranks) / n,
            "mrr": sum(1 / r for r in ranks if r) / n,
        }
    return report
