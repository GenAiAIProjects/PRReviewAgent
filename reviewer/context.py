"""Context Builder: turn raw PR files into what the model should see.

- drops noise (lockfiles, generated/minified/vendored files, binaries)
- annotates each diff with new-file line numbers
- enforces a token budget and records what was skipped and why
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

from reviewer.diff import commentable_lines, parse_patch, render_annotated
from reviewer.models import ChangedFile, PullRequest

NOISE_PATTERNS = [
    # lockfiles
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
    "uv.lock", "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock",
    # generated / minified / vendored
    "*.min.js", "*.min.css", "*.map", "*.pb.go", "*_pb2.py", "*.generated.*",
    "dist/*", "build/*", "vendor/*", "node_modules/*", "__snapshots__/*", "*.snap",
    # assets
    "*.png", "*.jpg", "*.jpeg", "*.gif", "*.svg", "*.ico", "*.pdf", "*.woff", "*.woff2",
]


def is_noise(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in NOISE_PATTERNS)


def estimate_tokens(text: str) -> int:
    return len(text) // 4 + 1  # rough; good enough for budgeting


@dataclass
class FileContext:
    path: str
    status: str
    annotated_diff: str
    commentable: set[int]
    est_tokens: int


@dataclass
class ReviewContext:
    pr: PullRequest
    files: list[FileContext] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)

    def file(self, path: str) -> FileContext | None:
        return next((f for f in self.files if f.path == path), None)


def build_context(pr: PullRequest, files: list[ChangedFile], max_tokens: int) -> ReviewContext:
    ctx = ReviewContext(pr=pr)
    used = 0

    for f in files:
        if f.status == "removed":
            ctx.skipped.append((f.filename, "deleted file"))
            continue
        if is_noise(f.filename):
            ctx.skipped.append((f.filename, "noise (lockfile/generated/asset)"))
            continue
        if not f.patch:
            ctx.skipped.append((f.filename, "no patch from GitHub (binary or too large)"))
            continue

        hunks = parse_patch(f.patch)
        annotated = render_annotated(hunks)
        tokens = estimate_tokens(annotated)
        if used + tokens > max_tokens:
            ctx.skipped.append((f.filename, f"over context budget ({max_tokens} tokens)"))
            continue

        used += tokens
        ctx.files.append(
            FileContext(
                path=f.filename,
                status=f.status,
                annotated_diff=annotated,
                commentable=commentable_lines(hunks),
                est_tokens=tokens,
            )
        )

    return ctx
