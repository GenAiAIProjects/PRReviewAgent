"""Unified-diff parsing.

GitHub gives each file's `patch` as unified-diff hunks. We annotate every line with
its NEW-file line number so the model can cite exact lines, and we keep the set of
lines GitHub will accept inline comments on (added + context lines, RIGHT side).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffLine:
    kind: Literal["add", "del", "ctx"]
    old_no: int | None
    new_no: int | None
    text: str


@dataclass
class Hunk:
    header: str
    lines: list[DiffLine] = field(default_factory=list)


def parse_patch(patch: str) -> list[Hunk]:
    hunks: list[Hunk] = []
    current: Hunk | None = None
    old_no = new_no = 0

    for raw in patch.splitlines():
        match = HUNK_RE.match(raw)
        if match:
            old_no, new_no = int(match.group(1)), int(match.group(3))
            current = Hunk(header=raw)
            hunks.append(current)
            continue
        if current is None or raw.startswith("\\"):  # "\ No newline at end of file"
            continue

        tag, text = raw[:1], raw[1:]
        if tag == "+":
            current.lines.append(DiffLine("add", None, new_no, text))
            new_no += 1
        elif tag == "-":
            current.lines.append(DiffLine("del", old_no, None, text))
            old_no += 1
        else:  # " " context (or an empty line)
            current.lines.append(DiffLine("ctx", old_no, new_no, text))
            old_no += 1
            new_no += 1

    return hunks


def commentable_lines(hunks: list[Hunk]) -> set[int]:
    """New-file line numbers a GitHub review comment can attach to."""
    return {line.new_no for h in hunks for line in h.lines if line.new_no is not None}


def added_lines(hunks: list[Hunk]) -> set[int]:
    return {line.new_no for h in hunks for line in h.lines if line.kind == "add" and line.new_no is not None}


def render_annotated(hunks: list[Hunk]) -> str:
    """Render hunks with a left column of new-file line numbers.

        12   unchanged line
        13 + added line
             - removed line   (no number: cannot be commented on)
    """
    out: list[str] = []
    for hunk in hunks:
        out.append(hunk.header)
        for line in hunk.lines:
            if line.kind == "add":
                out.append(f"{line.new_no:>6} + {line.text}")
            elif line.kind == "del":
                out.append(f"{'':>6} - {line.text}")
            else:
                out.append(f"{line.new_no:>6}   {line.text}")
    return "\n".join(out)
