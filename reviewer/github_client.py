"""Minimal GitHub REST client: read the PR (phase 1) and post reviews (phase 2)."""

from __future__ import annotations

import re

import httpx

from reviewer.models import ChangedFile, PullRequest

API = "https://api.github.com"
PR_URL_RE = re.compile(r"github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)")


class GitHubError(Exception):
    pass


class GitHubUnprocessable(GitHubError):
    """422: GitHub understood the request but rejected it (e.g. a comment on a line not in the diff)."""


def parse_pr_url(url: str) -> tuple[str, str, int]:
    match = PR_URL_RE.search(url)
    if not match:
        raise GitHubError(f"Not a GitHub PR URL: {url!r} (expected https://github.com/<owner>/<repo>/pull/<n>)")
    return match.group(1), match.group(2), int(match.group(3))


class GitHubClient:
    def __init__(self, token: str | None, timeout_s: float = 30.0):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pr-review-agent",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(base_url=API, headers=headers, timeout=timeout_s)

    def close(self) -> None:
        self._http.close()

    def _get(self, url: str, **params) -> httpx.Response:
        return self._check(self._http.get(url, params=params or None), url)

    def _check(self, resp: httpx.Response, url: str) -> httpx.Response:
        if resp.status_code == 404:
            raise GitHubError(f"GitHub 404 for {url}. Private repo? Set GITHUB_TOKEN in .env.")
        if resp.status_code in (401, 403):
            remaining = resp.headers.get("x-ratelimit-remaining")
            if remaining == "0":
                raise GitHubError("GitHub rate limit hit. Set GITHUB_TOKEN in .env to raise it.")
            raise GitHubError(f"GitHub {resp.status_code}: {resp.text[:300]}")
        if resp.status_code == 422:
            raise GitHubUnprocessable(f"GitHub 422 for {url}: {resp.text[:500]}")
        resp.raise_for_status()
        return resp

    def get_pull_request(self, owner: str, repo: str, number: int) -> PullRequest:
        data = self._get(f"/repos/{owner}/{repo}/pulls/{number}").json()
        return PullRequest(
            owner=owner,
            repo=repo,
            number=number,
            title=data.get("title") or "",
            body=data.get("body") or "",
            author=(data.get("user") or {}).get("login", ""),
            head_sha=data["head"]["sha"],
            base_ref=data["base"]["ref"],
            draft=bool(data.get("draft")),
        )

    def list_files(self, owner: str, repo: str, number: int) -> list[ChangedFile]:
        """All changed files (GitHub caps this endpoint at 3000 files)."""
        files: list[ChangedFile] = []
        url: str | None = f"/repos/{owner}/{repo}/pulls/{number}/files?per_page=100"
        while url:
            resp = self._get(url)
            for item in resp.json():
                files.append(
                    ChangedFile(
                        filename=item["filename"],
                        status=item["status"],
                        additions=item.get("additions", 0),
                        deletions=item.get("deletions", 0),
                        patch=item.get("patch"),
                    )
                )
            url = resp.links.get("next", {}).get("url")
        return files

    # ------------------------------------------------------------------ write side (phase 2)

    def get_authenticated_login(self) -> str | None:
        """Login of the token's user, or None if the token cannot read it."""
        try:
            return self._get("/user").json().get("login")
        except (GitHubError, httpx.HTTPStatusError):
            return None

    def get_head_sha(self, owner: str, repo: str, number: int) -> str:
        return self._get(f"/repos/{owner}/{repo}/pulls/{number}").json()["head"]["sha"]

    def list_reviews(self, owner: str, repo: str, number: int) -> list[dict]:
        reviews: list[dict] = []
        url: str | None = f"/repos/{owner}/{repo}/pulls/{number}/reviews?per_page=100"
        while url:
            resp = self._get(url)
            reviews.extend(resp.json())
            url = resp.links.get("next", {}).get("url")
        return reviews

    def create_review(self, owner: str, repo: str, number: int, payload: dict) -> dict:
        url = f"/repos/{owner}/{repo}/pulls/{number}/reviews"
        try:
            return self._check(self._http.post(url, json=payload), url).json()
        except GitHubError as exc:
            if "403" in str(exc) or "Resource not accessible" in str(exc):
                raise GitHubError(
                    f"{exc}\nPosting needs a token with 'Pull requests: Read and write' on this repo."
                ) from exc
            raise
