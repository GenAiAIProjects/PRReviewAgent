"""The core: review(pr) -> findings (-> GitHub review). Triggers (CLI now, webhook later) just call this."""

from __future__ import annotations

from reviewer.agents.reviewer import run_reviewer
from reviewer.config import Settings
from reviewer.context import ReviewContext, build_context
from reviewer.github_client import GitHubClient, parse_pr_url
from reviewer.llm import make_llm
from reviewer.models import SEVERITY_RANK, Finding, PublishOutcome, ReviewResult
from reviewer.publisher import find_existing_review, publish


def validate_findings(findings: list[Finding], ctx: ReviewContext) -> tuple[list[Finding], list[tuple[Finding, str]]]:
    """Drop findings that point at files/lines not in the diff, and exact duplicates.

    This is also an injection guard: whatever the model says, only findings anchored
    to real changed lines survive.
    """
    kept: list[Finding] = []
    dropped: list[tuple[Finding, str]] = []
    seen: set[tuple[str, int, str]] = set()

    for f in findings:
        file_ctx = ctx.file(f.file)
        if file_ctx is None:
            dropped.append((f, "file not in reviewed diff"))
            continue
        if f.line_start not in file_ctx.commentable:
            dropped.append((f, f"line {f.line_start} is not a changed/context line"))
            continue
        # A multi-line comment needs every line in the range to be in the diff.
        if f.line_end < f.line_start or any(
            n not in file_ctx.commentable for n in range(f.line_start, f.line_end + 1)
        ):
            f = f.model_copy(update={"line_end": f.line_start})
        key = (f.file, f.line_start, f.title.strip().lower())
        if key in seen:
            dropped.append((f, "duplicate"))
            continue
        seen.add(key)
        kept.append(f)

    kept.sort(key=lambda f: (SEVERITY_RANK[f.severity], -f.confidence, f.file, f.line_start))
    return kept, dropped


def review_pr(pr_url: str, settings: Settings, *, post: bool = False) -> ReviewResult:
    """Review a PR. With post=True, publish one GitHub review per head_sha (idempotent)."""
    owner, repo, number = parse_pr_url(pr_url)

    gh = GitHubClient(settings.github_token)
    try:
        pr = gh.get_pull_request(owner, repo, number)

        bot_login = None
        if post:
            bot_login = gh.get_authenticated_login()
            # Idempotency check BEFORE the LLM call: an already-reviewed commit costs nothing.
            existing = find_existing_review(gh, pr, bot_login)
            if existing:
                return ReviewResult(
                    pr=pr,
                    findings=[],
                    publish=PublishOutcome("already_posted", url=existing.get("html_url")),
                )

        files = gh.list_files(owner, repo, number)
        ctx = build_context(pr, files, settings.max_context_tokens)
        result = ReviewResult(
            pr=pr,
            findings=[],
            files_reviewed=[f.path for f in ctx.files],
            files_skipped=ctx.skipped,
        )

        if ctx.files:
            llm = make_llm(settings)
            try:
                raw_findings, usage = run_reviewer(llm, ctx)
            finally:
                llm.close()
            result.findings, result.dropped = validate_findings(raw_findings, ctx)
            result.usage = usage

        if post:
            result.publish = publish(gh, result, bot_login)
        return result
    finally:
        gh.close()
