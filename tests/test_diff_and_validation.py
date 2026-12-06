from reviewer.context import ReviewContext, build_context, is_noise
from reviewer.diff import added_lines, commentable_lines, parse_patch, render_annotated
from reviewer.models import ChangedFile, Finding, PullRequest
from reviewer.pipeline import validate_findings

PATCH = """\
@@ -1,3 +1,4 @@
 a
-b
+B
+c
 d
\\ No newline at end of file"""


def _pr() -> PullRequest:
    return PullRequest("o", "r", 1, "t", "", "me", "abc1234", "main", False)


def _finding(**kw) -> Finding:
    base = dict(
        file="src/x.py", line_start=2, line_end=2, category="bug", severity="high",
        confidence=0.9, title="t", explanation="e", suggested_fix=None,
    )
    base.update(kw)
    return Finding(**base)


def test_parse_patch_line_numbers():
    hunks = parse_patch(PATCH)
    assert len(hunks) == 1
    assert commentable_lines(hunks) == {1, 2, 3, 4}
    assert added_lines(hunks) == {2, 3}


def test_render_annotated():
    text = render_annotated(parse_patch(PATCH))
    assert "     2 + B" in text
    assert "       - b" in text
    assert "     4   d" in text


def test_noise_filter():
    assert is_noise("package-lock.json")
    assert is_noise("web/dist/app.min.js")
    assert not is_noise("src/auth.py")


def test_build_context_skips_noise_and_removed():
    files = [
        ChangedFile("src/x.py", "modified", 2, 1, PATCH),
        ChangedFile("yarn.lock", "modified", 10, 10, PATCH),
        ChangedFile("old.py", "removed", 0, 5, None),
        ChangedFile("img.bin", "modified", 0, 0, None),
    ]
    ctx = build_context(_pr(), files, max_tokens=10_000)
    assert [f.path for f in ctx.files] == ["src/x.py"]
    assert {p for p, _ in ctx.skipped} == {"yarn.lock", "old.py", "img.bin"}


def test_validate_findings_drops_bad_lines_files_and_dupes():
    ctx: ReviewContext = build_context(_pr(), [ChangedFile("src/x.py", "modified", 2, 1, PATCH)], 10_000)
    findings = [
        _finding(),                                  # ok
        _finding(),                                  # duplicate
        _finding(file="other.py"),                   # file not in diff
        _finding(line_start=99, line_end=99),        # line not in diff
        _finding(title="low", severity="low", line_start=3, line_end=50),  # line_end clamped
    ]
    kept, dropped = validate_findings(findings, ctx)
    assert [(f.title, f.line_start, f.line_end) for f in kept] == [("t", 2, 2), ("low", 3, 3)]
    assert len(dropped) == 3


def test_multiline_range_collapses_when_it_leaves_the_diff():
    patch = "@@ -1,2 +1,2 @@\n a\n+b\n@@ -10,2 +10,2 @@\n x\n+y"
    ctx = build_context(_pr(), [ChangedFile("src/x.py", "modified", 2, 0, patch)], 10_000)
    kept, _ = validate_findings([_finding(line_start=2, line_end=11)], ctx)  # spans two hunks
    assert (kept[0].line_start, kept[0].line_end) == (2, 2)
