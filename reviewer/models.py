"""Shared data types.

`Finding` is the contract every component agrees on: specialists produce it, the
aggregator/verifier/router consume it, the publisher turns it into GitHub comments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Category = Literal["security", "bug", "quality", "tests", "docs"]
Severity = Literal["critical", "high", "medium", "low"]

SEVERITY_RANK: dict[str, int] = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class Finding(BaseModel):
    """One review finding. Line numbers refer to the NEW version of the file."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(description="Path of the changed file, exactly as shown in the diff.")
    line_start: int = Field(description="First line (new-file line number) the finding refers to.")
    line_end: int = Field(description="Last line (new-file line number); same as line_start for one line.")
    category: Category
    severity: Severity
    confidence: float = Field(ge=0.0, le=1.0, description="0-1: how sure you are this is a real problem.")
    title: str = Field(description="One-line summary of the problem.")
    explanation: str = Field(description="Why it is a problem, with the concrete failing input or path.")
    suggested_fix: str | None = Field(description="Concrete fix, or null if none.")


class ReviewOutput(BaseModel):
    """What an LLM reviewer must return."""

    model_config = ConfigDict(extra="forbid")

    findings: list[Finding]


@dataclass
class PullRequest:
    owner: str
    repo: str
    number: int
    title: str
    body: str
    author: str
    head_sha: str
    base_ref: str
    draft: bool

    @property
    def ref(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


@dataclass
class ChangedFile:
    filename: str
    status: str  # added | modified | removed | renamed | copied | changed | unchanged
    additions: int
    deletions: int
    patch: str | None  # GitHub omits it for binary or very large diffs


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    calls: int = 0

    def add(self, other: "Usage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.reasoning_tokens += other.reasoning_tokens
        self.calls += other.calls


@dataclass
class PublishOutcome:
    status: str  # posted | posted_without_inline | already_posted | stale
    url: str | None = None
    detail: str = ""


@dataclass
class ReviewResult:
    pr: PullRequest
    findings: list[Finding]
    dropped: list[tuple[Finding, str]] = field(default_factory=list)  # (finding, reason)
    files_reviewed: list[str] = field(default_factory=list)
    files_skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)
    usage: Usage = field(default_factory=Usage)
    publish: PublishOutcome | None = None  # set only when posting to GitHub
