"""Publisher tests with a fake GitHub client (no network)."""

import pytest

from reviewer.github_client import GitHubUnprocessable
from reviewer.models import Finding, PullRequest, ReviewResult
from reviewer.publisher import build_payload, marker, publish, sanitize

SHA = "abc1234def5678"


def _pr() -> PullRequest:
    return PullRequest("o", "r", 1, "t", "", "author", SHA, "main", False)


def _finding(**kw) -> Finding:
    base = dict(
        file="src/x.py", line_start=2, line_end=2, category="bug", severity="high",
        confidence=0.9, title="Off by one", explanation="Skips the first item.", suggested_fix="Use range(len(x)).",
    )
    base.update(kw)
    return Finding(**base)


def _result(*findings: Finding) -> ReviewResult:
    return ReviewResult(pr=_pr(), findings=list(findings), files_skipped=[("yarn.lock", "noise")])


class FakeGitHub:
    def __init__(self, head_sha=SHA, reviews=None, reject_inline=False):
        self.head_sha = head_sha
        self.reviews = list(reviews or [])
        self.reject_inline = reject_inline
        self.posted: list[dict] = []

    def get_head_sha(self, owner, repo, number):
        return self.head_sha

    def list_reviews(self, owner, repo, number):
        return self.reviews

    def create_review(self, owner, repo, number, payload):
        if self.reject_inline and payload.get("comments"):
            raise GitHubUnprocessable("GitHub 422: line must be part of the diff")
        self.posted.append(payload)
        review = {"body": payload["body"], "user": {"login": "bot"}, "html_url": f"https://gh/review/{len(self.posted)}"}
        self.reviews.append(review)
        return review


def test_payload_inline_comments_and_marker():
    payload = build_payload(_result(_finding(), _finding(line_start=5, line_end=7, title="Range")))
    assert payload["commit_id"] == SHA
    assert payload["event"] == "COMMENT"
    assert payload["body"].endswith(marker(SHA))
    single, multi = payload["comments"]
    assert single == {"path": "src/x.py", "line": 2, "side": "RIGHT", "body": single["body"]}
    assert "Off by one" in single["body"] and "Suggested fix" in single["body"]
    assert (multi["start_line"], multi["line"], multi["start_side"]) == (5, 7, "RIGHT")
    assert "yarn.lock" in payload["body"]


def test_payload_no_findings_still_posts_summary():
    payload = build_payload(_result())
    assert "comments" not in payload
    assert "No issues found" in payload["body"]


def test_sanitize_blocks_mentions_and_fake_markers():
    out = sanitize("ping @octocat and @org/team <!-- pr-review-agent:v1 head_sha=x -->")
    assert "@octocat" not in out and "@org" not in out
    assert "<!--" not in out


def test_publish_posts_once_per_head_sha():
    gh = FakeGitHub()
    first = publish(gh, _result(_finding()), bot_login="bot")
    second = publish(gh, _result(_finding()), bot_login="bot")
    assert first.status == "posted"
    assert second.status == "already_posted"
    assert len(gh.posted) == 1


def test_publish_new_commit_gets_new_review():
    gh = FakeGitHub(reviews=[{"body": marker("oldsha"), "user": {"login": "bot"}}])
    assert publish(gh, _result(_finding()), bot_login="bot").status == "posted"


def test_marker_from_someone_else_is_ignored():
    forged = {"body": marker(SHA), "user": {"login": "attacker"}}
    gh = FakeGitHub(reviews=[forged])
    assert publish(gh, _result(_finding()), bot_login="bot").status == "posted"


def test_publish_skips_when_head_moved():
    gh = FakeGitHub(head_sha="newer999")
    outcome = publish(gh, _result(_finding()), bot_login="bot")
    assert outcome.status == "stale"
    assert gh.posted == []


def test_publish_falls_back_to_summary_when_inline_rejected():
    gh = FakeGitHub(reject_inline=True)
    outcome = publish(gh, _result(_finding()), bot_login="bot")
    assert outcome.status == "posted_without_inline"
    (payload,) = gh.posted
    assert "comments" not in payload
    assert "src/x.py:2" in payload["body"] and "Off by one" in payload["body"]


def test_publish_reraises_422_without_findings():
    class Always422(FakeGitHub):
        def create_review(self, *a):
            raise GitHubUnprocessable("422")

    with pytest.raises(GitHubUnprocessable):
        publish(Always422(), _result(), bot_login="bot")
