"""Publisher: turn a ReviewResult into ONE GitHub review per head_sha.

Idempotency: every review we post carries a hidden marker with the commit SHA it
reviewed. Before posting (and before spending LLM tokens) we look for a review by
the same GitHub user carrying the marker for the current SHA; if it exists, we skip.
A new push gives a new SHA, so it gets a fresh review.

We always post with event=COMMENT: the bot never approves or blocks a PR.
"""

from __future__ import annotations

import re

from reviewer.github_client import GitHubClient, GitHubUnprocessable
from reviewer.models import SEVERITY_RANK, Finding, PublishOutcome, PullRequest, ReviewResult

MARKER_PREFIX = "pr-review-agent:v1"
MAX_BODY_CHARS = 60_000  # GitHub's limit is 65,536

SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵"}


def marker(head_sha: str) -> str:
    return f"<!-- {MARKER_PREFIX} head_sha={head_sha} -->"


def sanitize(text: str) -> str:
    """Model output is untrusted (it read the PR). Keep it from pinging people or forging markers."""
    text = re.sub(r"@(?=[A-Za-z0-9])", "@​", text)  # break @mentions / @team pings
    return text.replace("<!--", "&lt;!--")


def _truncate(text: str, limit: int = MAX_BODY_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 40] + "\n\n…(truncated)"


def format_finding(f: Finding) -> str:
    parts = [
        f"**{SEVERITY_ICON[f.severity]} {f.severity.capitalize()} · {f.category}**: {sanitize(f.title)}",
        "",
        sanitize(f.explanation),
    ]
    if f.suggested_fix:
        parts += ["", f"**Suggested fix:** {sanitize(f.suggested_fix)}"]
    parts += ["", f"<sub>confidence {f.confidence:.2f} · automated review, may be wrong</sub>"]
    return "\n".join(parts)


def inline_comment(f: Finding) -> dict:
    comment = {"path": f.file, "line": f.line_end, "side": "RIGHT", "body": _truncate(format_finding(f))}
    if f.line_end > f.line_start:
        comment["start_line"] = f.line_start
        comment["start_side"] = "RIGHT"
    return comment


def format_summary(result: ReviewResult, *, inline: bool) -> str:
    """The review's top-level body. If inline=False, findings go here instead of on lines."""
    findings = result.findings
    lines = [f"### 🤖 AI review for `{result.pr.head_sha[:7]}`", ""]

    if not findings:
        lines.append("No issues found in the reviewed changes.")
    else:
        counts = {s: sum(f.severity == s for f in findings) for s in SEVERITY_RANK}
        tally = ", ".join(f"{SEVERITY_ICON[s]} {n} {s}" for s, n in counts.items() if n)
        lines.append(f"Found **{len(findings)}** issue(s): {tally}.")
        if inline:
            lines.append("See the inline comments.")
        else:
            lines += ["", "_Could not attach comments to lines, so they are listed here._"]
            for f in findings:
                loc = f"{f.line_start}" if f.line_start == f.line_end else f"{f.line_start}-{f.line_end}"
                lines += ["", "---", f"`{f.file}:{loc}`", "", format_finding(f)]

    if result.files_skipped:
        lines += ["", "<details><summary>Files not reviewed</summary>", ""]
        lines += [f"- `{p}`: {r}" for p, r in result.files_skipped]
        lines += ["", "</details>"]

    lines += ["", "<sub>Automated review. Findings can be wrong; use your judgement.</sub>"]
    return _truncate("\n".join(lines), MAX_BODY_CHARS - 200) + "\n" + marker(result.pr.head_sha)


def build_payload(result: ReviewResult, *, inline: bool = True) -> dict:
    payload = {
        "commit_id": result.pr.head_sha,
        "event": "COMMENT",
        "body": format_summary(result, inline=inline),
    }
    if inline and result.findings:
        payload["comments"] = [inline_comment(f) for f in result.findings]
    return payload


def find_existing_review(gh: GitHubClient, pr: PullRequest, bot_login: str | None) -> dict | None:
    """Our review for this exact head_sha, if one was already posted."""
    tag = marker(pr.head_sha)
    for review in gh.list_reviews(pr.owner, pr.repo, pr.number):
        if tag not in (review.get("body") or ""):
            continue
        # Only trust markers we wrote ourselves; anyone can paste the marker into a review.
        if bot_login and (review.get("user") or {}).get("login") != bot_login:
            continue
        return review
    return None


def publish(gh: GitHubClient, result: ReviewResult, bot_login: str | None) -> PublishOutcome:
    pr = result.pr

    # Don't post a review of an old commit if the author pushed while we were reviewing.
    current = gh.get_head_sha(pr.owner, pr.repo, pr.number)
    if current != pr.head_sha:
        return PublishOutcome("stale", detail=f"PR head moved to {current[:7]} during review; not posting.")

    # Re-check just before posting (cheap guard against a second run that finished first).
    existing = find_existing_review(gh, pr, bot_login)
    if existing:
        return PublishOutcome("already_posted", url=existing.get("html_url"))

    try:
        review = gh.create_review(pr.owner, pr.repo, pr.number, build_payload(result, inline=True))
        return PublishOutcome("posted", url=review.get("html_url"))
    except GitHubUnprocessable as exc:
        if not result.findings:
            raise
        # Usually a line GitHub won't accept a comment on. Fall back to one summary-only review.
        review = gh.create_review(pr.owner, pr.repo, pr.number, build_payload(result, inline=False))
        return PublishOutcome(
            "posted_without_inline", url=review.get("html_url"), detail=f"inline comments rejected: {exc}"
        )
