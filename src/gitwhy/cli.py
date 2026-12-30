from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__, gitio
from .agent import ask
from .index import Index
from .render import clean, render, render_history


def parse_target(target: str) -> tuple[str, int, int]:
    path, sep, span = target.rpartition(":")
    start, _, end = span.partition("-")
    if not sep or not path or not start.isdigit() or (end and not end.isdigit()):
        raise ValueError("expected FILE:LINE or FILE:START-END")
    return path, int(start), int(end or start)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gitwhy", description="Ask your git history why.")
    p.add_argument("-C", dest="repo", default=".", help="repository path (default: .)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("ask", help="ask a question about the history")
    a.add_argument("question", nargs="+")
    a.add_argument("-k", type=int, default=5, help="number of commits to show")
    a.add_argument("--trace", action="store_true", help="show each step of the retrieval loop")
    a.add_argument("--llm", action="store_true", help="have Claude write a cited answer (sends diffs to the API)")
    a.add_argument("--json", action="store_true")
    ln = sub.add_parser("line", help="why is this line here? e.g. gitwhy line src/app.py:42")
    ln.add_argument("target")
    sub.add_parser("index", help="build or refresh the index (ask does this automatically)")
    e = sub.add_parser("eval", help="benchmark retrieval on this repository")
    e.add_argument("--sample", type=int, default=200)
    sub.add_parser("mcp", help="run as an MCP server over stdio")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = Path(args.repo)
    try:
        if args.command == "line":
            path, start, end = parse_target(args.target)
            # git resolves -L paths from the current directory inside the repo
            print(render_history(gitio.line_history(repo, path, start, end), args.target))
            return 0
        if args.command == "mcp":
            from .mcp import serve
            serve(repo)
            return 0
        index = Index(repo)
        added = index.update()
        if added:
            print(f"indexed {added} new commit(s)", file=sys.stderr)
        if args.command == "index":
            print(f"{index.count()} commits indexed")
        elif args.command == "eval":
            from .evalkit import evaluate
            report = evaluate(index, args.sample)
            print(f"{report['queries']} queries over {report['commits']} commits (messages hidden)\n")
            print(f"{'system':<20}{'R@1':>7}{'R@5':>7}{'R@10':>7}{'MRR':>7}")
            for name, m in report["systems"].items():
                print(f"{name:<20}" + "".join(f"{v:>7.3f}" for v in m.values()))
        else:
            result = ask(index, " ".join(args.question), args.k)
            if args.json:
                print(json.dumps(asdict(result), indent=2))
                return 0
            print(render(result, args.trace))
            if args.llm and result.evidence:
                from .llm import synthesize
                print("\n" + clean(synthesize(index, result)))
        return 0
    except (gitio.GitError, ValueError, RuntimeError) as exc:
        print(f"gitwhy: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # API errors from the optional SDK
        if type(exc).__module__.startswith("anthropic"):
            print(f"gitwhy: Claude API error: {exc}", file=sys.stderr)
            return 1
        raise
