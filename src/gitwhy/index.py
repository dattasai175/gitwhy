"""SQLite FTS5 index over commit history. Lives inside .git, so it is never committed."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from . import gitio

COLUMNS = ("subject", "body", "files", "diff", "idents")
WEIGHTS = (6.0, 4.0, 3.0, 1.0, 1.5)  # bm25 weight per column: intent beats code
CODE_COLUMNS = ("files", "diff", "idents")  # everything except the commit message
SCHEMA = """
CREATE TABLE IF NOT EXISTS commits(
  id INTEGER PRIMARY KEY, hash TEXT UNIQUE, author TEXT, date TEXT,
  subject TEXT, body TEXT, files TEXT, diff TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
  subject, body, files, diff, idents, tokenize='porter unicode61');
"""
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})")


def split_identifiers(text: str) -> str:
    """retryBackoff -> 'retry Backoff', so plain-English questions match code."""
    parts: set[str] = set()
    for word in WORD.findall(text):
        pieces = CAMEL.sub(" ", word).split()
        if len(pieces) > 1:
            parts.update(pieces)
    return " ".join(sorted(parts))


class Index:
    def __init__(self, repo: Path, db_path: Path | None = None):
        self.repo = gitio.repo_root(repo)
        self.db = sqlite3.connect(db_path or gitio.git_dir(self.repo) / "gitwhy.db")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def update(self) -> int:
        """Sync with HEAD: add new commits, drop ones rebased away. Returns number added."""
        current = gitio.rev_list(self.repo)
        known = {r[0]: r[1] for r in self.db.execute("SELECT hash, id FROM commits")}
        stale = [(known[h],) for h in known.keys() - set(current)]
        new = [h for h in current if h not in known]
        with self.db:
            self.db.executemany("DELETE FROM commits WHERE id=?", stale)
            self.db.executemany("DELETE FROM fts WHERE rowid=?", stale)
            for c in gitio.read_commits(self.repo, new):
                files = "\n".join(c.files)
                cur = self.db.execute(
                    "INSERT INTO commits(hash,author,date,subject,body,files,diff) VALUES(?,?,?,?,?,?,?)",
                    (c.hash, c.author, c.date, c.subject, c.body, files, c.diff))
                idents = split_identifiers(f"{c.diff}\n{files}")
                self.db.execute(
                    "INSERT INTO fts(rowid,subject,body,files,diff,idents) VALUES(?,?,?,?,?,?)",
                    (cur.lastrowid, c.subject, c.body, files, c.diff, idents))
        return len(new)

    @staticmethod
    def _match(terms: list[str], columns: tuple[str, ...]) -> str:
        ors = " OR ".join('"%s"' % t.replace('"', "") for t in terms)
        return "{%s} : (%s)" % (" ".join(columns), ors)

    def search(self, terms: list[str], limit: int = 20,
               columns: tuple[str, ...] = COLUMNS) -> list[sqlite3.Row]:
        if not terms:
            return []
        weights = ",".join(map(str, WEIGHTS))
        return self.db.execute(
            f"SELECT c.* FROM fts JOIN commits c ON c.id = fts.rowid WHERE fts MATCH ? "
            f"ORDER BY bm25(fts,{weights}), c.date DESC LIMIT ?",
            (self._match(terms, columns), limit)).fetchall()

    def matching_ids(self, term: str, columns: tuple[str, ...] = COLUMNS) -> set[int]:
        rows = self.db.execute("SELECT rowid FROM fts WHERE fts MATCH ?",
                               (self._match([term], columns),))
        return {r[0] for r in rows}

    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM commits").fetchone()[0]

    def get(self, sha: str) -> sqlite3.Row | None:
        if not re.fullmatch(r"[0-9a-f]{4,40}", sha):
            return None
        return self.db.execute("SELECT * FROM commits WHERE hash LIKE ? LIMIT 1",
                               (sha + "%",)).fetchone()

    def reverted_by(self, sha: str) -> str | None:
        for row in self.db.execute("SELECT hash, body FROM commits WHERE body LIKE '%This reverts commit%'"):
            if any(sha.startswith(t) for t in REVERTS.findall(row["body"])):
                return row["hash"]
        return None
