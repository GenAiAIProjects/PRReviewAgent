# PR Review Agent

A multi-agent GitHub pull-request reviewer, built in phases toward the production
design in `prReviewAgent.png`. The LLM is Sarvam (`sarvam-105b` via the
OpenAI-compatible V2 chat completions API).

## Current phase: 1 (walking skeleton)

`review <pr_url>` → fetch PR + diff from GitHub → Context Builder (noise filter,
line-annotated diff, token budget) → one reviewer LLM call with structured output →
validate findings against real diff lines → print.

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
```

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
  pipeline.py       review_pr(): the core function; validates findings
  cli.py            command line entry point
tests/              offline tests (no network)
```

## Roadmap

| Phase | Adds |
|---|---|
| 1 | Single reviewer CLI (this) |
| 2 | Publisher: one GitHub review per head_sha, idempotent |
| 3 | Verifier agent |
| 4 | Webhook intake (HMAC, filter, dedupe) + queue + worker, GitHub App |
| 5 | Postgres: runs, findings, cost |
| 6 | Confidence router + human review queue |
| 7 | Parallel specialists + aggregator |
| 8 | Hardening: injection evals, fork gating, cancel-on-push, DLQ, budgets |
