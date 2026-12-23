"""`scout parse [--dry-run]` and its output (`scout/parse.py`)."""

import pytest

from conftest import load_fixture
from scout import cli, parse, paths, pipeline
from scout.protocol import ClipOutcome, ParseSummary, PostingResult

APPLIED_PATH = "companies/nimbulon/senior-applied-ml-engineer/job-description.md"
EXAMPLE = """\
written   companies/nimbulon/senior-applied-ml-engineer/job-description.md   (flags: none)
written   companies/acme/backend-engineer/job-description.md                 (flags: asks-for-german)
already   companies/nimbulon/senior-applied-ml-engineer/job-description.md
rejected  20261201-223435-1e06e9ee62e004b8.json   no company name: no job data on the page and the URL doesn't name one
---
4 clips: 2 written, 1 already written, 1 rejected, 0 errors
"""


def outcome(clip, **posting):
    return ClipOutcome(clip=clip, posting=PostingResult(**posting))


def put(name: str, file: str) -> None:
    (paths.INBOX / file).write_text(load_fixture(name).model_dump_json(), encoding="utf-8")


def test_print_summary_matches_the_task_example(capsys):
    summary = ParseSummary(results=[
        outcome("clips/done/a.json", outcome="written", path=APPLIED_PATH, title="T", company="C"),
        outcome("clips/done/b.json", outcome="written", path="companies/acme/backend-engineer/job-description.md",
                title="T", company="C", flags=["asks-for-german"]),
        outcome("clips/done/c.json", outcome="already", path=APPLIED_PATH, title="T", company="C"),
        outcome("clips/rejected/20261201-223435-1e06e9ee62e004b8.json", outcome="rejected",
                reason="no company name: no job data on the page and the URL doesn't name one"),
    ])
    assert parse.print_summary(summary) == 0
    assert capsys.readouterr().out == EXAMPLE


def test_print_summary_errors_and_several_flags(capsys):
    summary = ParseSummary(results=[
        outcome("clips/done/a.json", outcome="written", path="companies/x/y/job-description.md", title="T",
                company="C", flags=["guard", "company-from-url"]),
        outcome("clips/rejected/b.json", outcome="error", reason="internal error: RuntimeError: boom"),
    ])
    assert parse.print_summary(summary) == 1
    assert capsys.readouterr().out == (
        "written   companies/x/y/job-description.md   (flags: guard, company-from-url)\n"
        "error     b.json   internal error: RuntimeError: boom\n"
        "---\n"
        "2 clips: 1 written, 0 already written, 0 rejected, 1 errors\n"
    )


def test_print_summary_empty_inbox(capsys):
    assert parse.print_summary(ParseSummary(results=[])) == 0
    assert capsys.readouterr().out == "---\n0 clips: 0 written, 0 already written, 0 rejected, 0 errors\n"


def test_scout_parse_writes_and_rejects_exits_0(scout_paths, capsys):
    put("ashby-applied", "20261201-000001-a.json")
    put("ashby-applied", "20261201-000002-b.json")
    (paths.INBOX / "20261201-000003-c.json").write_text("{", encoding="utf-8")
    assert cli.main(["parse"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"written   {APPLIED_PATH}   (flags: none)"
    assert lines[1] == f"already   {APPLIED_PATH}"
    assert lines[2].startswith("rejected  20261201-000003-c.json   invalid clip: ")
    assert lines[3:] == ["---", "3 clips: 1 written, 1 already written, 1 rejected, 0 errors"]
    assert (scout_paths / APPLIED_PATH).is_file()
    assert not list(paths.INBOX.iterdir())


def test_scout_parse_exits_1_on_an_error_and_writes_the_others(scout_paths, monkeypatch, capsys):
    real_render = pipeline.render
    bad = load_fixture("pages/ashby-review").key

    def render(posting, hits):
        if posting.key == bad:
            raise RuntimeError("boom")
        return real_render(posting, hits)

    monkeypatch.setattr(pipeline, "render", render)
    put("ashby-applied", "20261201-000001-a.json")
    put("pages/ashby-review", "20261201-000002-b.json")
    put("pages/lever-builders", "20261201-000003-c.json")
    assert cli.main(["parse"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines[:3]] == ["written", "error", "written"]
    assert lines[1] == "error     20261201-000002-b.json   internal error: RuntimeError: boom"
    assert lines[-1] == "3 clips: 2 written, 0 already written, 0 rejected, 1 errors"


def test_scout_parse_with_a_broken_config_exits_1_and_says_why(scout_paths, capsys):
    paths.CONFIG.write_text("{", encoding="utf-8")
    put("ashby-applied", "20261201-000001-a.json")
    put("pages/lever-builders", "20261201-000002-b.json")
    assert cli.main(["parse"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"error     20261201-000001-a.json   config error: {paths.CONFIG}: ")
    assert lines[1].startswith(f"error     20261201-000002-b.json   config error: {paths.CONFIG}: ")
    assert lines[-1] == "2 clips: 0 written, 0 already written, 0 rejected, 2 errors"
    assert sorted(p.name for p in paths.INBOX.iterdir()) == ["20261201-000001-a.json", "20261201-000002-b.json"]


def test_scout_parse_dry_run_changes_nothing(scout_paths, capsys):
    put("ashby-applied", "20261201-000001-a.json")
    put("pages/lever-builders", "20261201-000002-b.json")
    before = {
        p.relative_to(scout_paths).as_posix(): (p.stat().st_size if p.is_file() else -1, p.stat().st_mtime_ns)
        for p in sorted(scout_paths.rglob("*"))
    }
    assert cli.main(["parse", "--dry-run"]) == 0
    after = {
        p.relative_to(scout_paths).as_posix(): (p.stat().st_size if p.is_file() else -1, p.stat().st_mtime_ns)
        for p in sorted(scout_paths.rglob("*"))
    }
    assert after == before
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"written   {APPLIED_PATH}")
    assert out[-2] == "2 clips: 2 written, 0 already written, 0 rejected, 0 errors"
    assert out[-1] == "dry run: nothing was written or moved"


def test_parse_is_a_cli_command():
    args = cli.build_parser().parse_args(["parse", "--dry-run"])
    assert args.dry_run is True
    assert cli.build_parser().parse_args(["parse"]).dry_run is False
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["parse", "--bogus"])
