"""`scout retry list | last N | all | clip NAME` (`scout/retry.py`): rejected clips parsed again."""

import json
import subprocess
from pathlib import Path

import pytest

from conftest import load_fixture
from scout import cli, paths, pipeline, retry

APPLIED_PATH = "companies/nimbulon/senior-applied-ml-engineer/job-description.md"
APPLIED = load_fixture("ashby-applied")
REVIEW = load_fixture("pages/ashby-review")
LEVER = load_fixture("pages/lever-builders")
# A page no parser can read, before or after a fix: no job data, no text.
HOPELESS = APPLIED.model_copy(update={
    "key": "00000000000000ff",
    "clip": APPLIED.clip.model_copy(update={"url": "https://example.com/x", "page_title": "", "job_postings": [], "page_text": ""}),
})


def reject(stored, stamp: str) -> Path:
    """`stored` as a clip rejected at `stamp`, with its reason file."""
    clip = paths.REJECTED / f"{stamp}-{stored.key}.json"
    clip.write_text(stored.model_dump_json(), encoding="utf-8")
    note(clip).write_text("an old reason\n", encoding="utf-8")
    return clip


def note(clip: Path) -> Path:
    return clip.with_name(f"{clip.stem}.reason.txt")


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def listing(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size if p.is_file() else -1, p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
    }


@pytest.fixture
def four(scout_paths):
    """Four rejected postings, oldest first: three that pass now, and the newest one hopeless."""
    return [
        reject(APPLIED, "20261201-120000"),
        reject(REVIEW, "20261202-120000"),
        reject(LEVER, "20261203-120000"),
        reject(HOPELESS, "20261204-120000"),
    ]


# --- a clip that passes, a clip that fails again ------------------------------------------------


def test_a_clip_that_passes_now_is_written_and_moves_to_done(scout_paths, capsys):
    clip = reject(APPLIED, "20261201-120000")
    assert cli.main(["retry", "all"]) == 0
    assert (scout_paths / APPLIED_PATH).is_file()
    assert names(paths.DONE) == [clip.name]
    assert names(paths.REJECTED) == []  # the old reason is gone too
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "retrying 1 clips of 1 postings"
    assert out[1] == f"written   {APPLIED_PATH}   (flags: none)"


def test_a_clip_that_fails_again_stays_with_a_fresh_reason(scout_paths):
    clip = reject(HOPELESS, "20261201-120000")
    before = clip.read_bytes()
    assert cli.main(["retry", "all"]) == 0  # a reject is normal, not an error
    assert names(paths.REJECTED) == [clip.name, note(clip).name]
    assert clip.read_bytes() == before
    reason = note(clip).read_text(encoding="utf-8")
    assert reason.strip() and reason != "an old reason\n"


def test_a_crash_leaves_the_clip_in_rejected_and_exits_1(scout_paths, monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "render", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    clip = reject(APPLIED, "20261201-120000")
    assert cli.main(["retry", "all"]) == 1
    assert clip.is_file()
    assert note(clip).read_text(encoding="utf-8") == "internal error: RuntimeError: boom\n"


def test_a_broken_config_changes_nothing(scout_paths, capsys):
    clip = reject(APPLIED, "20261201-120000")
    paths.CONFIG.write_text("{", encoding="utf-8")
    assert cli.main(["retry", "all"]) == 1
    assert clip.is_file()
    assert note(clip).read_text(encoding="utf-8") == "an old reason\n"
    assert "config error" in capsys.readouterr().out


def test_a_retried_clip_can_be_filtered(scout_paths):
    settings = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    settings["filter"] = {"enabled": True, "max_german_level": "B1"}
    paths.CONFIG.write_text(json.dumps(settings), encoding="utf-8")
    extra = "Requirements: Deutsch (C1) and English."  # the regex layer rejects it; no model call
    data = APPLIED.clip.job_postings[0]
    stored = APPLIED.model_copy(update={"clip": APPLIED.clip.model_copy(update={
        "page_text": f"{APPLIED.clip.page_text}\n{extra}",
        "job_postings": [{**data, "description": f"{data['description']}<p>{extra}</p>"}],
    })})
    clip = reject(stored, "20261201-120000")
    assert cli.main(["retry", "all"]) == 0
    assert names(paths.REJECTED) == []
    assert names(paths.FILTERED) == [f"{clip.stem}.decision.json", clip.name, note(clip).name]


# --- choosing ------------------------------------------------------------------------------------


def test_last_takes_the_newest_postings(four):
    assert cli.main(["retry", "last", "2"]) == 0
    assert names(paths.DONE) == [four[2].name]  # the newest is hopeless, the second newest passes
    assert four[0].is_file() and four[1].is_file() and four[3].is_file()
    assert note(four[1]).read_text(encoding="utf-8") == "an old reason\n"  # not touched


def test_last_counts_postings_not_clips(scout_paths):
    old = reject(REVIEW, "20261201-120000")
    clips = [reject(APPLIED, f"2026120{day}-120000") for day in (2, 3, 4)]
    assert retry.last(1) == [clips[::-1]]
    assert retry.last(2) == [clips[::-1], [old]]


def test_last_with_more_than_there_are_takes_all(four):
    assert retry.last(99) == retry.everything()
    assert len(retry.everything()) == 4


def test_all_retries_every_posting(four):
    assert cli.main(["retry", "all"]) == 0
    assert names(paths.DONE) == sorted(c.name for c in four[:3])
    assert names(paths.REJECTED) == [four[3].name, note(four[3]).name]


@pytest.mark.parametrize("ending", ["", ".json"])
def test_clip_retries_only_that_one(four, ending):
    assert cli.main(["retry", "clip", four[0].stem + ending]) == 0
    assert names(paths.DONE) == [four[0].name]
    assert all(clip.is_file() for clip in four[1:])


@pytest.mark.parametrize("name", ["nope", "../rejected/x.json", "*", ""])
def test_an_unknown_clip_exits_1_and_changes_nothing(four, scout_paths, capsys, name):
    before = listing(scout_paths)
    assert cli.main(["retry", "clip", name]) == 1
    assert "no rejected clip is called" in capsys.readouterr().err
    assert listing(scout_paths) == before


def test_nothing_rejected(scout_paths, capsys):
    paths.REJECTED.rmdir()  # not even the folder
    assert cli.main(["retry", "all"]) == 0
    assert cli.main(["retry", "list"]) == 0
    assert "0 of 0 rejected postings would pass now" in capsys.readouterr().out


# --- one posting, delivered once -----------------------------------------------------------------


def test_several_clips_of_one_posting_give_one_file(scout_paths):
    clips = [reject(APPLIED, f"2026120{day}-120000") for day in (1, 2)]
    outcomes = [r.posting.outcome for r in retry.run(retry.everything()).results]
    assert outcomes == ["written", "already"]
    assert names(paths.DONE) == [c.name for c in clips]
    assert names(paths.REJECTED) == []


def test_a_posting_the_consumer_took_is_not_written_again(scout_paths, capsys):
    first = reject(APPLIED, "20261202-120000")
    cli.main(["retry", "all"])
    (scout_paths / APPLIED_PATH).unlink()  # the consumer moved it out
    second = reject(APPLIED, "20261201-120000")
    capsys.readouterr()

    assert cli.main(["retry", "list"]) == 0
    assert capsys.readouterr().out.startswith(f"already   {second.name}   delivered before\n")
    assert cli.main(["retry", "all"]) == 0
    assert not (scout_paths / APPLIED_PATH).exists()
    assert names(paths.DONE) == sorted([first.name, second.name])
    assert f"already   {second.name}   delivered before" in capsys.readouterr().out


def test_a_clip_in_done_is_not_its_own_earlier_delivery(scout_paths):
    # The server dry-runs a clip in done/ (`moved_away`): alone there, it isn't "delivered before".
    clip = reject(APPLIED, "20261201-120000")
    cli.main(["retry", "all"])
    (scout_paths / APPLIED_PATH).unlink()
    assert pipeline.process_clip(paths.DONE / clip.name, dry_run=True).posting.outcome == "written"


# --- list ----------------------------------------------------------------------------------------


def test_list_says_what_would_pass_and_changes_nothing(four, scout_paths, capsys):
    before = listing(scout_paths)
    assert cli.main(["retry", "list"]) == 0
    assert listing(scout_paths) == before
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"rejected  {four[3].name}   ")
    assert [line.split()[:2] for line in out[1:4]] == [["passes", c.name] for c in reversed(four[:3])]
    assert out[3] == f"passes    {four[0].name}   companies/nimbulon/senior-applied-ml-engineer"
    assert out[5] == "3 of 4 rejected postings would pass now; nothing was changed"


def test_list_shows_the_clip_that_passes_when_the_newest_does_not(scout_paths, capsys):
    good = reject(APPLIED, "20261201-120000")
    reject(HOPELESS.model_copy(update={"key": APPLIED.key}), "20261202-120000")
    assert cli.main(["retry", "list"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"passes    {good.name}   ")
    assert "1 of 1 rejected postings" in out


# --- the command tree ----------------------------------------------------------------------------


@pytest.mark.parametrize("args", [
    ["retry"], ["retry", "bogus"], ["retry", "last"], ["retry", "last", "0"], ["retry", "last", "-1"],
    ["retry", "last", "three"], ["retry", "last", "²"], ["retry", "clip"],
])
def test_wrong_arguments_are_refused(scout_paths, args, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2


def test_make_retry_lists_by_default_and_passes_args_on():
    root = Path(__file__).resolve().parent.parent

    def dry(*args):
        return subprocess.run(["make", "--no-print-directory", "-n", "retry", *args], cwd=root, capture_output=True, text=True, check=True).stdout

    assert dry().rstrip().endswith("-m scout retry list")
    assert dry("ARGS=last 3").rstrip().endswith("-m scout retry last 3")
