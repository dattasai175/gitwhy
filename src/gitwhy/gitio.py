"""Thin, safe wrappers around the git CLI."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

MARK = "\x01C\x01"
END = "\x02"
FORMAT = f"{MARK}%H%x00%an%x00%aI%x00%s%x00%b{END}"
# Generated files drown out the human-written signal.
NOISE = re.compile(r"(\.lock$|-lock\.(json|yaml)$|\.min\.(js|css)$|\.map$|\.svg$|\.ipynb$)")
MAX_DIFF_CHARS = 20_000
# Never let repository config run external programs or change the output shape.
SAFE_DIFF = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-show-signature",
             "--src-prefix=a/", "--dst-prefix=b/"]


class GitError(RuntimeError):
    pass


@dataclass
class Commit:
    hash: str
    author: str
    date: str
    subject: str
    body: str
    files: list[str] = field(default_factory=list)
    diff: str = ""  # changed lines only, prefixed with + or -


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
        capture_output=True, text=True, errors="replace",
    )
    if proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {args[0]} failed")
    return proc.stdout


def repo_root(path: Path) -> Path:
    return Path(git(path, "rev-parse", "--show-toplevel").strip())


def git_dir(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--absolute-git-dir").strip())


def rev_list(repo: Path) -> list[str]:
    return git(repo, "rev-list", "--no-merges", "HEAD").split()


def parse_log(text: str) -> Iterator[Commit]:
    for chunk in text.split(MARK)[1:]:
        header, _, patch = chunk.partition(END)
        sha, author, date, subject, body = header.split("\x00", 4)
        commit = Commit(sha, author, date, subject, body.strip())
        lines: list[str] = []
        size, skip, in_hunk = 0, False, False
        for line in patch.splitlines():
            if line.startswith("diff --git "):
                path = line.rsplit(" b/", 1)[-1]
                commit.files.append(path)
                skip, in_hunk = bool(NOISE.search(path)), False
            elif line.startswith("@@"):
                in_hunk = True
            elif in_hunk and not skip and line[:1] in "+-" and size < MAX_DIFF_CHARS:
                lines.append(line)
                size += len(line) + 1
        commit.diff = "\n".join(lines)
        yield commit


def read_commits(repo: Path, hashes: list[str]) -> Iterator[Commit]:
    for i in range(0, len(hashes), 200):
        out = git(repo, "log", "--no-walk=unsorted", "-p", "--unified=0", "-M",
                  *SAFE_DIFF, f"--format={FORMAT}", *hashes[i:i + 200])
        yield from parse_log(out)


def line_history(repo: Path, path: str, start: int, end: int) -> list[Commit]:
    """Every commit that shaped lines start..end of path, newest first."""
    out = git(repo, "log", f"-L{start},{end}:{path}", *SAFE_DIFF, f"--format={FORMAT}")
    return list(parse_log(out))
