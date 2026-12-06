"""Command line entry point.

    python -m reviewer review https://github.com/<owner>/<repo>/pull/<n>
    python -m reviewer review <url> --json
    python -m reviewer review <url> --post     # also post it as a GitHub review (once per commit)
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from reviewer.config import ConfigError, load_settings
from reviewer.github_client import GitHubError
from reviewer.llm import LLMError
from reviewer.models import ReviewResult
from reviewer.pipeline import review_pr


def _print_publish(result: ReviewResult) -> None:
    p = result.publish
    if p is None:
        return
    messages = {
        "posted": "Posted review",
        "posted_without_inline": "Posted review (findings in summary; inline comments were rejected)",
        "already_posted": "Already reviewed this commit; nothing posted",
        "stale": "Not posted",
    }
    print(f"GitHub: {messages.get(p.status, p.status)}" + (f": {p.url}" if p.url else ""))
    if p.detail:
        print(f"  {p.detail}")
    print()


def _print_text(result: ReviewResult) -> None:
    pr = result.pr
    print(f'PR {pr.ref} "{pr.title}" @ {pr.head_sha[:7]}')
    if result.publish and result.publish.status == "already_posted":
        _print_publish(result)
        return
    print(f"Reviewed {len(result.files_reviewed)} file(s)")
    for path, reason in result.files_skipped:
        print(f"  skipped {path}: {reason}")
    u = result.usage
    print(
        f"LLM calls: {u.calls} | tokens: prompt {u.prompt_tokens}, "
        f"completion {u.completion_tokens} (reasoning {u.reasoning_tokens})"
    )
    print()

    if not result.findings:
        print("No findings.")
    for i, f in enumerate(result.findings, 1):
        lines = f"{f.line_start}" if f.line_start == f.line_end else f"{f.line_start}-{f.line_end}"
        print(f"{i}. [{f.severity.upper()}][{f.category}] {f.file}:{lines}  (confidence {f.confidence:.2f})")
        print(f"   {f.title}")
        print(f"   {f.explanation}")
        if f.suggested_fix:
            print(f"   Fix: {f.suggested_fix}")
        print()

    if result.dropped:
        print(f"Dropped {len(result.dropped)} finding(s) during validation:")
        for f, reason in result.dropped:
            print(f"  - {f.file}:{f.line_start} {f.title!r}: {reason}")
        print()

    _print_publish(result)


def _to_json(result: ReviewResult) -> str:
    return json.dumps(
        {
            "pr": asdict(result.pr),
            "findings": [f.model_dump() for f in result.findings],
            "dropped": [{"finding": f.model_dump(), "reason": r} for f, r in result.dropped],
            "files_reviewed": result.files_reviewed,
            "files_skipped": [{"path": p, "reason": r} for p, r in result.files_skipped],
            "usage": asdict(result.usage),
            "publish": asdict(result.publish) if result.publish else None,
        },
        indent=2,
    )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(prog="pr-review", description="AI pull request reviewer")
    sub = parser.add_subparsers(dest="command", required=True)
    review = sub.add_parser("review", help="Review a GitHub pull request and print findings")
    review.add_argument("pr_url", help="https://github.com/<owner>/<repo>/pull/<n>")
    review.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    review.add_argument(
        "--post", action="store_true",
        help="Post the review on the PR (one review per commit; needs 'Pull requests: write')",
    )
    args = parser.parse_args()

    try:
        settings = load_settings()
        result = review_pr(args.pr_url, settings, post=args.post)
    except (ConfigError, GitHubError, LLMError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(_to_json(result))
    else:
        _print_text(result)


if __name__ == "__main__":
    main()
