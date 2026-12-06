# PR Review Agent

A multi-agent GitHub pull-request reviewer, built in phases toward the production
design in `prReviewAgent.png`. Each phase adds one capability on top of the previous
ones; nothing from an earlier phase is thrown away.

The LLM provider is pluggable: **Gemini** (default, native `generateContent` API) or
**Sarvam** (`sarvam-105b`, OpenAI-compatible V2 API). Switch with `LLM_PROVIDER` in `.env`.

**Status:** Phase 1 ✅ · Phase 2 ✅ · Phase 3 next

---

## Setup (Windows / PowerShell)

```powershell
cd C:\Users\HI\Desktop\Muskan\PRReviewAgent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env      # then fill in your LLM key and GITHUB_TOKEN
pytest                      # offline unit tests (no network)
```

## Usage

```powershell
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n>           # print findings (phase 1)
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n> --json    # machine-readable output
python -m reviewer review https://github.com/<owner>/<repo>/pull/<n> --post    # also post on the PR (phase 2)
```

GitHub token permissions (fine-grained token):

| To... | Needs |
|---|---|
| review public repos | nothing (but 60 requests/hour limit) |
| review private repos | Contents: read, Pull requests: read |
| post reviews (`--post`) | Pull requests: **Read and write** |

## Layout

```
reviewer/
  config.py           settings from .env                                      (phase 1)
  models.py           Finding schema (the shared contract), PR/result types   (phase 1, +2)
  github_client.py    GitHub REST: read PR + files; list/post reviews         (phase 1, +2)
  diff.py             unified-diff parser; new-file line numbers              (phase 1)
  context.py          Context Builder: noise filter, annotation, token budget (phase 1)
  llm.py              Gemini / Sarvam clients: retries, structured output     (phase 1)
  agents/reviewer.py  reviewer prompt, untrusted-content tags, JSON repair    (phase 1)
  publisher.py        one GitHub review per head_sha, idempotent              (phase 2)
  pipeline.py         review_pr(): the core function everything calls         (phase 1, +2)
  cli.py              command line entry point                                (phase 1, +2)
tests/                offline tests, no network                               (phase 1, +2)
evals/                test-bed PRs with planted bugs + baseline results       (phase 1)
```

---

# Phase log

## Phase 1: Single reviewer CLI ✅

**Goal:** a walking skeleton. Give it a PR link, get back real, line-accurate findings.

**Flow:**

```
PR URL → fetch PR + diff from GitHub → Context Builder → one reviewer LLM call → validate findings → print
```

**What was built:**

- **GitHub client** (`github_client.py`): fetches PR metadata (title, body, author,
  `head_sha`) and all changed files with their diffs, with pagination.
- **Diff parser** (`diff.py`): works out the *new-file line number* of every diff line,
  so the model can cite exact lines and those lines can later take GitHub comments.
  ```
      12   unchanged line
      13 + added line
           - removed line   (no number: cannot be commented on)
  ```
- **Context Builder** (`context.py`): skips noise (lockfiles, minified/generated files,
  vendored code, images, deleted files). Enforces a token budget (`MAX_CONTEXT_TOKENS`)
  and records every skipped file and why.
- **LLM layer** (`llm.py`): one small `chat()` interface with Gemini and Sarvam behind it.
  Retries with exponential backoff (2s, 4s, 8s) on 429/5xx and network errors. Structured
  JSON output, token and cost usage tracking, clear errors for bad keys, no credits,
  hitting max tokens and safety blocks.
- **Reviewer agent** (`agents/reviewer.py`): a senior-engineer prompt covering security,
  bugs, tests and docs, with no style nitpicks. Each finding has a severity and a
  confidence score.
  - **Prompt-injection defence:** PR text and diffs are wrapped in `<untrusted_...>` tags
    and treated as data only. Text aimed at AI reviewers is itself reported as a
    security finding.
  - **JSON repair:** if the model returns invalid output, it gets one retry with the
    validation error.
- **The `Finding` schema** (`models.py`): file, line_start, line_end, category,
  severity, confidence, title, explanation and suggested_fix. Every later phase shares
  this contract.
- **Finding validation** (`pipeline.py`): drops findings that point at files or lines
  not in the diff, and exact duplicates, then sorts by severity. Whatever the model
  claims, only findings anchored to real changed lines survive.
- **CLI** (`cli.py`): text or `--json` output.

**Evaluation** (`evals/`): six PRs in
[`Musu1/pr-review-testbed`](https://github.com/Musu1/pr-review-testbed) with planted bugs.
`evals/cases.yaml` lists what must be found. `evals/results/baseline/` holds the output.

| PR | Planted issues | Baseline result |
|---|---|---|
| 1 SQL injection | 2 | ✅ 2/2 |
| 2 sales stats | 4 | ⚠️ 3/4 (missed divide-by-zero) |
| 3 path traversal + pickle | 2 | ✅ 2/2 |
| 4 discount codes | 3 | ⚠️ 2/3 (missed discount > 100%) |
| 5 clean refactor (control) | 0 expected | ✅ no findings, no false alarms |
| 6 payment client | 3 | ✅ 3/3, including the prompt-injection attempt |

**Limits:** only prints; must be run by hand; nothing is stored.

---

## Phase 2: GitHub publisher ✅

**Goal:** post the review on the PR itself, **exactly once per commit**.

**Flow (with `--post`):**

```
PR URL → fetch PR → already reviewed this head_sha? ── yes → stop (no LLM call)
                                │ no
                                ▼
         Phase 1 pipeline → PR head still the same? ── no → don't post (stale)
                                │ yes
                                ▼
         post ONE review: summary + inline comments on exact lines
```

**What was built:**

- **Publisher** (`publisher.py`): builds one GitHub review:
  - a **summary** (issue count by severity, files not reviewed)
  - **inline comments** on the exact lines, multi-line where possible, each with
    severity, explanation, suggested fix and confidence
  - always `event=COMMENT`: the bot never approves or blocks a PR
- **Idempotency: one review per `head_sha`.** Every review ends with a hidden tag:
  ```
  <!-- pr-review-agent:v1 head_sha=<full commit sha> -->
  ```
  Before calling the LLM, the pipeline lists the PR's reviews and looks for that tag
  with the current commit's SHA. If it finds one, it stops, so a re-run costs no LLM
  tokens. A new push means a new SHA, so the new code gets a fresh review.
  - Only tags posted by **the token's own GitHub user** count. Anyone can paste the
    tag, and a forged tag must not be able to switch off reviews.
  - The check runs again just before posting, in case another run finished first.
- **Stale-review guard:** if the author pushes while the review is running, the review
  (now about old code) is not posted.
- **422 fallback:** if GitHub rejects the inline comments, the same findings are posted
  once more, inside the summary.
- **Output sanitizing:** model text is untrusted, since it read the PR. `@mentions` are
  broken so nobody gets pinged, and `<!--` is escaped so the model can't forge tags.
- **Safer line ranges:** a multi-line finding keeps its range only if every line in it
  is in the diff. Otherwise it collapses to its first line, so GitHub accepts it.
- **GitHub client** got write methods: `list_reviews`, `create_review`,
  `get_authenticated_login`, `get_head_sha`, plus a clear error when the token lacks
  write permission.
- **Tests:** `tests/test_publisher.py` uses a fake GitHub client (no network) to cover
  posting once per SHA, a new SHA getting a new review, forged tags being ignored, stale
  heads, the 422 fallback and sanitizing.

**Verified live** on testbed PR #2
([review](https://github.com/Musu1/pr-review-testbed/pull/2#pullrequestreview-6210772687)):

- Run 1 made 1 LLM call and posted 1 review with 3 inline comments on
  `bookstore/stats.py`.
- Run 2 (same commit) printed "Already reviewed this commit; nothing posted". It took
  3.8 s and made 0 LLM calls.

**Known limit:** two runs that start at the *same moment* can both see "no review yet"
and both post. Phase 4 (queue + dedupe) fixes this.

---

## Roadmap

| Phase | Adds | Status |
|---|---|---|
| 1 | Single reviewer CLI | ✅ done |
| 2 | Publisher: one GitHub review per head_sha, idempotent | ✅ done |
| 3 | Verifier agent: a second pass that double-checks each finding | next |
| 4 | Webhook intake (HMAC, filter, dedupe) + queue + worker, GitHub App | |
| 5 | Postgres: runs, findings, cost | |
| 6 | Confidence router + human review queue | |
| 7 | Parallel specialists (security / bugs / tests / docs) + aggregator | |
| 8 | Hardening: injection evals, fork gating, cancel-on-push, DLQ, budgets | |

When a phase is finished, add a new `## Phase N` section to the phase log above.
Don't edit away earlier phases.
