"""The retrieval loop: guardrail -> retrieve -> grade -> rewrite -> answer.

Deterministic on purpose: every decision is recorded in the trace and works offline.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from .index import CAMEL, COLUMNS, WORD, Index

STOPWORDS = frozenset("""
a about add added after all also an and any are as at be been before being but by can change changed code
commit could did do does doing done for from had has have how i if in into is it its just made make makes
me more my no not now of on one only or our out over remove removed should so some than that the their them
then there these they this those to up us use used uses using was we were what when where which who why
will with would you your file line function class def return import self none true false
""".split())
GOOD_COVERAGE = 0.6
RRF_K = 60


@dataclass
class Evidence:
    hash: str
    author: str
    date: str
    subject: str
    quote: str
    files: list[str]
    coverage: float
    reverted_by: str | None = None


@dataclass
class Result:
    question: str
    evidence: list[Evidence] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    confidence: str = "none"  # none | weak | good


def terms_of(text: str) -> list[str]:
    """Searchable terms, splitting identifiers, in first-seen order."""
    out: dict[str, None] = {}
    for word in WORD.findall(text):
        for piece in CAMEL.sub(" ", word).replace("_", " ").split():
            p = piece.lower()
            if len(p) > 1 and p not in STOPWORDS:
                out[p] = None
    return list(out)


def idf_weights(index: Index, terms: list[str], columns: tuple[str, ...]) -> tuple[dict, dict]:
    n = max(index.count(), 1)
    matches = {t: index.matching_ids(t, columns) for t in terms}
    weights = {t: math.log(1 + n / len(ids)) for t, ids in matches.items() if ids}
    return weights, matches


def grade(row_id: int, weights: dict, matches: dict) -> float:
    """Share of the question's rarity-weighted terms that this commit contains."""
    total = sum(weights.values())
    return sum(w for t, w in weights.items() if row_id in matches[t]) / total if total else 0.0


def expand(rows: list, known: list[str], n_commits: int, limit: int = 4) -> list[str]:
    """Pseudo-relevance feedback: borrow terms the best hits agree on."""
    votes: Counter[str] = Counter()
    for row in rows[:n_commits]:
        votes.update(set(terms_of(f"{row['subject']} {row['files']} {row['diff'][:3000]}")))
    skip = set(known)
    agreed = [(c, len(t), t) for t, c in votes.items() if c >= 2 and len(t) > 3 and t not in skip]
    return [t for *_, t in sorted(agreed, key=lambda x: (-x[0], -x[1], x[2]))[:limit]]


def fuse(*rankings: list, weights: tuple[float, ...]) -> list:
    """Weighted reciprocal rank fusion."""
    score: Counter[int] = Counter()
    rows = {}
    for ranking, weight in zip(rankings, weights):
        for rank, row in enumerate(ranking):
            score[row["id"]] += weight / (RRF_K + rank + 1)
            rows[row["id"]] = row
    return [rows[i] for i, _ in score.most_common()]


def best_quote(row, weights: dict) -> str:
    """The single line (message first, then diff) that best explains the match."""
    message = [s.strip() for s in row["body"].splitlines() if s.strip()]
    code = [s.strip() for s in row["diff"].splitlines() if len(s.strip()) > 3]

    def score(line: str) -> float:
        found = set(terms_of(line))
        return sum(w for t, w in weights.items() if t in found)

    for pool in (message, code):
        best = max(pool, key=score, default="")
        if best and score(best) > 0:
            return best[:200]
    return (message or code or [""])[0][:200]


def retrieve(index: Index, question: str, limit: int = 5, columns: tuple[str, ...] = COLUMNS,
             rewrite: bool = True) -> tuple[list, dict, dict, list[str], str]:
    """Returns (rows, weights, matches, trace, confidence)."""
    trace: list[str] = []
    terms = terms_of(question)
    weights, matches = idf_weights(index, terms, columns)
    unknown = [t for t in terms if t not in weights]
    trace.append(f"guardrail: terms={terms} unknown={unknown}")
    # Refuse rather than answer from one stray word of an off-topic question.
    if not weights or len(weights) / len(terms) < 0.34:
        trace.append("guardrail: question does not match this repository, stopping")
        return [], weights, matches, trace, "none"

    rows = index.search(list(weights), limit=50, columns=columns)
    top = max((grade(r["id"], weights, matches) for r in rows[:limit]), default=0.0)
    trace.append(f"retrieve: {len(rows)} candidates, best coverage {top:.2f}")

    if rewrite and top < GOOD_COVERAGE:
        extra = expand(rows, terms, 5)
        if extra:
            second = index.search(list(weights) + extra, limit=50, columns=columns)
            rows = fuse(rows, second, weights=(2.0, 1.0))
            trace.append(f"grade: weak, rewrote query with {extra}")
        else:
            trace.append("grade: weak, nothing to expand with")
    else:
        trace.append("grade: good enough, no rewrite" if top >= GOOD_COVERAGE else "grade: rewrite off")

    rows = rows[:limit]
    top = max((grade(r["id"], weights, matches) for r in rows), default=0.0)
    covered_all = len(weights) == len(terms)
    confidence = "good" if top >= GOOD_COVERAGE and covered_all else "weak"
    return rows, weights, matches, trace, confidence


def to_evidence(index: Index, row, weights: dict, matches: dict) -> Evidence:
    return Evidence(
        hash=row["hash"], author=row["author"], date=row["date"][:10], subject=row["subject"],
        quote=best_quote(row, weights), files=row["files"].split("\n")[:5],
        coverage=round(grade(row["id"], weights, matches), 2),
        reverted_by=index.reverted_by(row["hash"]))


def ask(index: Index, question: str, limit: int = 5) -> Result:
    rows, weights, matches, trace, confidence = retrieve(index, question, limit)
    evidence = [to_evidence(index, r, weights, matches) for r in rows]
    trace.append(f"answer: {len(evidence)} receipts, confidence={confidence}")
    return Result(question, evidence, trace, confidence)
