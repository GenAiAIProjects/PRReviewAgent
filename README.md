# PR Review Agent

A multi-agent GitHub pull-request reviewer, built in phases toward the production
design in `prReviewAgent.png`. The LLM is Sarvam (`sarvam-105b` via the
OpenAI-compatible V2 chat completions API).

## Current phase: 2 (publisher)

`review <pr_url>` → fetch PR + diff from GitHub → Context Builder (noise filter,
line-annotated diff, token budget) → one reviewer LLM call with structured output →
validate findings against real diff lines → print.

With `--post`, the result is also published as **one GitHub review per head commit**:
inline comments on the exact lines plus a summary, always as `COMMENT` (never
approve / request changes). Idempotency: each review carries a hidden
`<!-- pr-review-agent:v1 head_sha=... -->` marker. If a review by the same GitHub user
with the marker for the current SHA exists, nothing is posted and the LLM is not
called. A new push means a new SHA and a fresh review. If the PR moves while the
review runs, the stale review is not posted. If GitHub rejects the inline comments,
the findings go into the summary instead.

## Setup (Windows / PowerShell)

```powershell
cd C:\Users\HI\Desktop\Muskan\PRReviewAgent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env      # then put your SARVAM_API_KEY (and GITHUB_TOKEN) in .env
pytest                      # offline unit tests
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n>
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n> --json
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n> --post   # publish on the PR
```

`--post` needs a `GITHUB_TOKEN` with **Pull requests: Read and write** on the repo.

## Layout

```
reviewer/
  config.py         settings from .env
  models.py         Finding schema (the shared contract), PR/file/result types
  github_client.py  GitHub REST: PR metadata + changed files
  diff.py           unified-diff parser; new-file line numbers; commentable lines
  context.py        Context Builder: noise filter, annotation, token budget
  llm.py            Sarvam client: retries/backoff, structured output, usage
  agents/reviewer.py  the reviewer prompt + JSON parsing/repair
  publisher.py      one GitHub review per head_sha: payload, marker, idempotency
  pipeline.py       review_pr(): the core function; validates findings; optional publish
  cli.py            command line entry point
tests/              offline tests (no network)
```

## Roadmap

| Phase | Adds |
|---|---|
| 1 | Single reviewer CLI |
| 2 | Publisher: one GitHub review per head_sha, idempotent (this) |
| 3 | Verifier agent |
| 4 | Webhook intake (HMAC, filter, dedupe) + queue + worker, GitHub App |
| 5 | Postgres: runs, findings, cost |
| 6 | Confidence router + human review queue |
| 7 | Parallel specialists + aggregator |
| 8 | Hardening: injection evals, fork gating, cancel-on-push, DLQ, budgets |
