"""Plain-text output, shared by the CLI and the MCP server."""

from __future__ import annotations

import re

from .agent import Result

# Commit text is written by strangers: keep terminal escape sequences out.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    return CONTROL.sub("", text)


def render(result: Result, trace: bool = False) -> str:
    lines: list[str] = []
    if trace:
        lines += [f"  . {step}" for step in result.trace] + [""]
    if not result.evidence:
        lines.append("No answer in this history. Try naming a file, function or symptom.")
        return clean("\n".join(lines))
    if result.confidence == "weak":
        lines.append("Weak match: treat these as leads, not as the answer.\n")
    for i, e in enumerate(result.evidence, 1):
        lines.append(f"{i}. {e.hash[:7]}  {e.date}  {e.author}")
        lines.append(f"   {e.subject}")
        if e.quote:
            lines.append(f"   > {e.quote}")
        lines.append(f"   files: {', '.join(e.files[:3])}")
        if e.reverted_by:
            lines.append(f"   !! later reverted by {e.reverted_by[:7]}")
    return clean("\n".join(lines))


def render_history(commits: list, target: str) -> str:
    if not commits:
        return f"No history for {target}."
    lines = [f"{target} was shaped by {len(commits)} commit(s), newest first:\n"]
    for c in commits:
        lines.append(f"{c.hash[:7]}  {c.date[:10]}  {c.author}\n   {c.subject}")
        for body_line in [b for b in c.body.splitlines() if b.strip()][:4]:
            lines.append(f"   | {body_line}")
        for diff_line in c.diff.splitlines()[:4]:
            lines.append(f"     {diff_line[:120]}")
        lines.append("")
    return clean("\n".join(lines).rstrip())
