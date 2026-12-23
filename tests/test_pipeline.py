"""The pipeline (`scout/pipeline.py`): one clip from clips/inbox/ to the output folder.

Every test runs with `scout_paths`, so clips/ and companies/ live in `tmp_path`. Clips are v1
`StoredClip` files built from the fixtures with `load_fixture` (untrusted job-page data).
The shared-folder tests set `output.dir` in the config copy to `tmp_path/shared`.
"""

import fcntl
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from conftest import FIXTURES, load_fixture
from scout import config, paths, pipeline
from scout.protocol import StoredClip

APPLIED_PATH = "companies/nimbulon/senior-applied-ml-engineer/job-description.md"
GOLDEN = sorted(p.name[: -len(".expected.md")] for p in (FIXTURES / "pages").glob("*.expected.md"))


def put(stored: StoredClip, name: str | None = None) -> Path:
    """Write `stored` into the temp inbox as a v1 clip file; return its path."""
    name = name or f"20261201-120000-{stored.key}.json"
    path = paths.INBOX / name
    path.write_text(stored.model_dump_json(), encoding="utf-8")
    return path


def with_key(stored: StoredClip, key: str) -> StoredClip:
    return stored.model_copy(update={"key": key})


def with_clip(stored: StoredClip, **changes) -> StoredClip:
    return stored.model_copy(update={"clip": stored.clip.model_copy(update=changes)})


def listing(root: Path) -> dict[str, tuple[int, int]]:
    """Every file and folder under `root`: relative path → (size, mtime in ns)."""
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size if p.is_file() else -1, p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
    }


def companies_files() -> list[str]:
    """Everything written under companies/ (the site and ban lists there are not ours)."""
    lists = {paths.SITES, paths.BANNED}
    return sorted(
        p.relative_to(paths.COMPANIES).as_posix() for p in paths.COMPANIES.rglob("*") if p.is_file() and p not in lists
    )


# --- written ---------------------------------------------------------------------------------


def test_ashby_applied_is_written_byte_equal_to_the_golden_file(scout_paths):
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "written"
    assert out.posting.path == APPLIED_PATH
    assert out.posting.title == "Senior Applied ML Engineer"
    assert out.posting.company == "Nimbulon"
    assert out.posting.flags == []
    assert out.posting.reason is None
    assert (scout_paths / APPLIED_PATH).read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()
    assert out.clip == f"clips/done/{clip.name}"
    assert not clip.exists()
    assert (paths.DONE / clip.name).is_file()
    assert not list((scout_paths / APPLIED_PATH).parent.glob("*.tmp"))


@pytest.mark.parametrize("name", GOLDEN)
def test_real_fixture_is_written_byte_equal_to_its_golden_file(scout_paths, name):
    clip = put(load_fixture(f"pages/{name}"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "written", out.posting.reason
    written = scout_paths / out.posting.path
    assert written.read_bytes() == (FIXTURES / "pages" / f"{name}.expected.md").read_bytes()
    assert out.clip == f"clips/done/{clip.name}"


def test_run_inbox_writes_every_fixture(scout_paths):
    names = ["ashby-applied"] + [f"pages/{n}" for n in GOLDEN]
    for i, name in enumerate(names):
        put(load_fixture(name), f"20261201-1200{i:02d}-{load_fixture(name).key}.json")
    summary = pipeline.run_inbox()
    assert [r.posting.outcome for r in summary.results] == ["written"] * len(names)
    assert [r.clip for r in summary.results] == sorted(r.clip for r in summary.results)  # oldest first
    for name, result in zip(names, summary.results):
        golden = FIXTURES / f"{name}.expected.md"
        assert (scout_paths / result.posting.path).read_bytes() == golden.read_bytes(), name
    assert not list(paths.INBOX.iterdir())


def test_flags_are_reported(scout_paths):
    stored = load_fixture("ashby-applied")
    job = dict(stored.clip.job_postings[0])
    job["hiringOrganization"] = None  # company from the URL
    out = pipeline.process_clip(put(with_clip(stored, job_postings=[job])))
    assert out.posting.outcome == "written"
    assert out.posting.flags == ["company-from-url"]
    assert out.posting.company == "nimbulon.example"


# --- already written, clashes -----------------------------------------------------------------


def test_same_posting_again_is_already_and_the_file_is_untouched(scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored, "20261201-120000-a.json"))
    file = scout_paths / APPLIED_PATH
    before = (file.read_bytes(), file.stat().st_mtime_ns)

    later = stored.model_copy(update={"received_at": stored.received_at.replace(day=2)})
    clip = put(later, "20261202-090000-b.json")
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "already"
    assert out.posting.path == APPLIED_PATH
    assert out.posting.title == "Senior Applied ML Engineer"
    assert out.posting.company == "Nimbulon"
    assert (file.read_bytes(), file.stat().st_mtime_ns) == before
    assert out.clip == "clips/done/20261202-090000-b.json"
    assert not clip.exists()
    assert companies_files() == ["nimbulon/senior-applied-ml-engineer/job-description.md"]


def test_written_but_not_moved_is_already_then_moved(scout_paths):
    clip = put(load_fixture("ashby-applied"))
    pipeline.process_clip(clip)
    # A crash between writing and moving: the clip is still in the inbox.
    clip.write_bytes((paths.DONE / clip.name).read_bytes())
    (paths.DONE / clip.name).unlink()
    file = scout_paths / APPLIED_PATH
    mtime = file.stat().st_mtime_ns

    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "already"
    assert out.clip == f"clips/done/{clip.name}"
    assert not clip.exists()
    assert (paths.DONE / clip.name).is_file()
    assert file.stat().st_mtime_ns == mtime


def test_same_company_and_title_with_another_key_gets_a_key_suffix(scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    other = with_key(stored, "abcdef0123456789")
    out = pipeline.process_clip(put(other))
    assert out.posting.outcome == "written"
    assert out.posting.path == "companies/nimbulon/senior-applied-ml-engineer-abcdef/job-description.md"
    text = (scout_paths / out.posting.path).read_text(encoding="utf-8")
    assert 'scout_key: "abcdef0123456789"' in text
    assert (scout_paths / APPLIED_PATH).read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()

    # The suffixed folder is checked the same way: the same key again is `already`.
    again = pipeline.process_clip(put(other, "20261203-000000-again.json"))
    assert again.posting.outcome == "already"
    assert again.posting.path == out.posting.path


def test_no_free_folder_is_a_reject(scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    pipeline.process_clip(put(with_key(stored, "abcdef0123456789")))
    out = pipeline.process_clip(put(with_key(stored, "abcdef9999999999")))
    assert out.posting.outcome == "rejected"
    assert out.posting.reason.startswith("no free folder: ")
    assert len(companies_files()) == 2


def test_existing_key_reads_the_front_matter(tmp_path):
    file = tmp_path / "job-description.md"
    file.write_text('---\nscout_format: 1\nscout_key: "0123456789abcdef"\n---\n\nscout_key: "x"\n', encoding="utf-8")
    assert pipeline.existing_key(file) == "0123456789abcdef"
    file.write_text("no front matter\n", encoding="utf-8")
    assert pipeline.existing_key(file) is None
    assert pipeline.existing_key(tmp_path / "missing.md") is None


# --- rejected ----------------------------------------------------------------------------------


def assert_rejected(out, clip: Path, reason_start: str) -> str:
    assert out.posting.outcome == "rejected"
    assert out.posting.reason.startswith(reason_start), out.posting.reason
    assert out.posting.path is None and out.posting.title is None
    assert out.clip == f"clips/rejected/{clip.name}"
    assert not clip.exists()
    assert (paths.REJECTED / clip.name).is_file()
    reason = (paths.REJECTED / f"{clip.stem}.reason.txt").read_text(encoding="utf-8")
    assert reason == out.posting.reason + "\n"
    assert "\n" not in out.posting.reason
    assert companies_files() == []
    return reason


def test_broken_json_is_rejected(scout_paths):
    clip = paths.INBOX / "20261201-120000-broken.json"
    clip.write_text('{"format": 1, "key": ', encoding="utf-8")
    assert_rejected(pipeline.process_clip(clip), clip, "invalid clip: ")


def test_wrong_fields_are_rejected_with_the_first_error(scout_paths):
    clip = paths.INBOX / "20261201-120000-v0.json"
    clip.write_bytes((FIXTURES / "ashby-applied-v0.json").read_bytes())  # a v0 clip is not a StoredClip
    assert_rejected(pipeline.process_clip(clip), clip, "invalid clip: ")


def test_extract_failure_is_rejected_with_its_reason(scout_paths):
    stored = with_clip(load_fixture("ashby-applied"), job_postings=[], url="https://example.com/jobs/1")
    clip = put(stored)
    out = pipeline.process_clip(clip)
    assert_rejected(out, clip, "no company name: no job data on the page and the URL doesn't name one")


def test_title_without_letters_is_rejected_with_a_readable_reason(scout_paths):
    stored = load_fixture("ashby-applied")
    job = dict(stored.clip.job_postings[0], title="+++")
    clip = put(with_clip(stored, job_postings=[job]))
    assert_rejected(pipeline.process_clip(clip), clip, "no letters or digits in the title '+++'")


def test_output_check_problem_is_rejected_and_nothing_written(scout_paths, monkeypatch):
    seen = []

    def fake_check(text, source=None):
        seen.append(source)
        return ["line 3 has trailing spaces", "second problem"]

    monkeypatch.setattr(pipeline, "check_output", fake_check)
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert_rejected(out, clip, "output check failed: line 3 has trailing spaces")
    assert out.posting.reason == "output check failed: line 3 has trailing spaces"
    assert seen[0][0] == "html" and seen[0][1] == load_fixture("ashby-applied").clip.job_postings[0]["description"]


def test_page_text_source_is_checked_as_text(scout_paths, monkeypatch):
    seen = []
    monkeypatch.setattr(pipeline, "check_output", lambda text, source=None: seen.append(source) or [])
    stored = with_clip(load_fixture("ashby-applied"), job_postings=[])
    out = pipeline.process_clip(put(stored))
    assert out.posting.outcome == "written"
    assert seen == [("text", stored.clip.page_text)]


# --- rule 6: the job data belongs to the page the user saw --------------------------------

RULE_6_TITLE = "title not on the page you saw (2 of 3 words missing); the job data may be for another job"


def another_jobs_data() -> StoredClip:
    """Nimbulon's page, but job data left over from another job (as on a single-page site)."""
    stored = load_fixture("ashby-applied")
    job = dict(stored.clip.job_postings[0], title="Senior Quantum Gardener")
    return with_clip(stored, job_postings=[job])


def test_job_data_for_another_job_is_rejected(scout_paths, monkeypatch):
    calls = []
    real_render = pipeline.render
    monkeypatch.setattr(pipeline, "render", lambda *a: calls.append(1) or real_render(*a))
    stored = another_jobs_data()
    assert "Gardener" not in stored.clip.page_text and "Gardener" not in stored.clip.page_title
    clip = put(stored)
    out = pipeline.process_clip(clip)
    reason = assert_rejected(out, clip, RULE_6_TITLE)
    assert reason == RULE_6_TITLE + "\n"
    assert calls == []  # checked right after extract, before anything is rendered


def test_company_from_another_job_is_rejected(scout_paths):
    stored = load_fixture("ashby-applied")
    job = dict(stored.clip.job_postings[0], hiringOrganization={"name": "Zyxwv Qwpfg"})
    clip = put(with_clip(stored, job_postings=[job]))
    assert_rejected(
        pipeline.process_clip(clip), clip,
        "company not on the page you saw (2 of 2 words missing); the job data may be for another job",
    )


def test_dry_run_reports_rule_6_the_same_way(scout_paths):
    clip = put(another_jobs_data())
    before = listing(scout_paths)
    out = pipeline.process_clip(clip, dry_run=True)
    assert out.posting.outcome == "rejected"
    assert out.posting.reason == RULE_6_TITLE
    assert out.clip == f"clips/inbox/{clip.name}"
    assert listing(scout_paths) == before


def test_title_found_only_in_the_tab_passes(scout_paths):
    stored = another_jobs_data()
    stored = with_clip(stored, page_title="Senior Quantum Gardener - Nimbulon")
    out = pipeline.process_clip(put(stored))
    assert out.posting.outcome == "written", out.posting.reason


# --- errors ---------------------------------------------------------------------------------------


def test_crash_in_render_is_an_error_and_the_others_are_still_written(scout_paths, monkeypatch, capsys):
    real_render = pipeline.render
    bad = load_fixture("pages/ashby-review")

    def render(posting, hits):
        if posting.key == bad.key:
            raise RuntimeError("boom\nsecond line")
        return real_render(posting, hits)

    monkeypatch.setattr(pipeline, "render", render)
    put(load_fixture("ashby-applied"), "20261201-000001-a.json")
    bad_clip = put(bad, "20261201-000002-b.json")
    put(load_fixture("pages/lever-builders"), "20261201-000003-c.json")
    summary = pipeline.run_inbox()
    assert [r.posting.outcome for r in summary.results] == ["written", "error", "written"]
    error = summary.results[1]
    assert error.posting.reason == "internal error: RuntimeError: boom second line"
    assert error.clip == "clips/rejected/20261201-000002-b.json"
    reason = (paths.REJECTED / "20261201-000002-b.reason.txt").read_text(encoding="utf-8")
    assert reason == "internal error: RuntimeError: boom second line\n"
    assert not bad_clip.exists()
    assert "Traceback" in capsys.readouterr().err
    assert len(companies_files()) == 2


def test_failed_move_leaves_the_clip_in_the_inbox(scout_paths, monkeypatch):
    real_move = pipeline._move
    broken = [True]

    def broken_move(clip, folder):
        if broken[0]:
            raise PermissionError("no access")
        return real_move(clip, folder)

    monkeypatch.setattr(pipeline, "_move", broken_move)
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "error"
    assert out.posting.reason == "internal error: PermissionError: no access"
    assert out.clip == f"clips/inbox/{clip.name}"
    assert clip.exists()
    assert (scout_paths / APPLIED_PATH).is_file()

    # The next run, with moving fixed, finds the file and moves the clip on.
    broken[0] = False
    again = pipeline.process_clip(clip)
    assert again.posting.outcome == "already"
    assert again.clip == f"clips/done/{clip.name}"


def test_failed_move_of_a_reject_is_an_error(scout_paths, monkeypatch):
    monkeypatch.setattr(pipeline, "_move", lambda clip, folder: (_ for _ in ()).throw(OSError("disk full")))
    clip = paths.INBOX / "20261201-120000-broken.json"
    clip.write_text("{", encoding="utf-8")
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "error"
    assert out.posting.reason == "internal error: OSError: disk full"
    assert out.clip == f"clips/inbox/{clip.name}"
    assert clip.exists()


def test_broken_config_is_an_error_and_the_clip_stays_in_the_inbox(scout_paths, capsys):
    paths.CONFIG.write_text("{", encoding="utf-8")
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "error"
    assert out.posting.reason.startswith(f"config error: {paths.CONFIG}: ")
    assert "\n" not in out.posting.reason
    assert out.clip == f"clips/inbox/{clip.name}"
    assert clip.exists()
    assert not list(paths.REJECTED.iterdir()) and not list(paths.DONE.iterdir())
    assert companies_files() == []
    assert "Traceback" not in capsys.readouterr().err


def test_run_inbox_with_a_broken_config_processes_nothing(scout_paths, monkeypatch, capsys):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["parse"] = {"guard_patterns": ["("]}  # a regex that doesn't compile
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    put(load_fixture("ashby-applied"), "20261201-000001-a.json")
    (paths.INBOX / "20261201-000002-b.json").write_text("{", encoding="utf-8")  # would be a reject
    before = listing(scout_paths)
    loads = []
    real_load = config.load
    monkeypatch.setattr(config, "load", lambda: loads.append(1) or real_load())

    summary = pipeline.run_inbox()
    assert len(loads) == 1
    assert [r.posting.outcome for r in summary.results] == ["error", "error"]
    assert [r.clip for r in summary.results] == ["clips/inbox/20261201-000001-a.json", "clips/inbox/20261201-000002-b.json"]
    reason = summary.results[0].posting.reason
    assert reason.startswith(f"config error: {paths.CONFIG}: parse.guard_patterns")
    assert all(r.posting.reason == reason for r in summary.results)
    assert listing(scout_paths) == before
    assert "Traceback" not in capsys.readouterr().err


def test_run_inbox_loads_the_config_once(scout_paths, monkeypatch):
    for i in range(3):
        put(load_fixture("ashby-applied"), f"20261201-00000{i}-x.json")
    loads = []
    real_load = config.load
    monkeypatch.setattr(config, "load", lambda: loads.append(1) or real_load())
    summary = pipeline.run_inbox()
    assert [r.posting.outcome for r in summary.results] == ["written", "already", "already"]
    assert len(loads) == 1


# --- dry run, lock ------------------------------------------------------------------------------


def test_dry_run_changes_nothing_on_disk(scout_paths):
    put(load_fixture("ashby-applied"), "20261201-000001-a.json")
    put(load_fixture("ashby-applied"), "20261201-000002-b.json")
    broken = paths.INBOX / "20261201-000003-c.json"
    broken.write_text("{", encoding="utf-8")
    before = listing(scout_paths)
    summary = pipeline.run_inbox(dry_run=True)
    assert listing(scout_paths) == before
    assert [r.posting.outcome for r in summary.results] == ["written", "written", "rejected"]
    assert summary.results[0].posting.path == APPLIED_PATH
    assert [r.clip for r in summary.results] == [
        "clips/inbox/20261201-000001-a.json", "clips/inbox/20261201-000002-b.json", "clips/inbox/20261201-000003-c.json",
    ]


def test_dry_run_reports_already(scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied"), "20261201-000001-a.json"))
    clip = put(load_fixture("ashby-applied"), "20261201-000002-b.json")
    before = listing(scout_paths)
    out = pipeline.process_clip(clip, dry_run=True)
    assert out.posting.outcome == "already"
    assert out.clip == f"clips/inbox/{clip.name}"
    assert listing(scout_paths) == before


def test_two_threads_process_each_clip_exactly_once(scout_paths, monkeypatch):
    names = ["ashby-applied", "pages/ashby-review", "pages/lever-builders", "pages/join-werkstudent", "pages/xing-backend"]
    for i, name in enumerate(names):
        put(load_fixture(name), f"20261201-00000{i}-x.json")
    calls = []
    real_extract = pipeline.extract

    def counting_extract(stored):
        calls.append(stored.key)
        return real_extract(stored)

    monkeypatch.setattr(pipeline, "extract", counting_extract)
    results = []
    start = threading.Barrier(2)

    def run():
        start.wait()
        results.extend(pipeline.run_inbox().results)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert len(results) == 5
    assert sorted(r.clip for r in results) == [f"clips/done/20261201-00000{i}-x.json" for i in range(5)]
    assert all(r.posting.outcome == "written" for r in results)
    assert sorted(calls) == sorted(load_fixture(n).key for n in names)
    assert len(companies_files()) == 5


def test_lock_is_a_plain_lock():
    assert isinstance(pipeline.LOCK, type(threading.Lock()))


# --- the file lock ------------------------------------------------------------------------

HOLDER = """
import fcntl, sys
f = open(sys.argv[1], "a")
fcntl.flock(f, fcntl.LOCK_EX)
print("locked", flush=True)
sys.stdin.read()
"""


def hold_lock():
    """Another process holding `clips/pipeline.lock`; close its stdin to release it."""
    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", HOLDER, str(paths.PIPELINE_LOCK)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    assert proc.stdout.readline() == "locked\n"
    return proc


@pytest.mark.parametrize("dry_run", [False, True])
def test_process_clip_waits_for_another_process_holding_the_file_lock(scout_paths, dry_run):
    clip = put(load_fixture("ashby-applied"))
    holder = hold_lock()
    try:
        results = []
        worker = threading.Thread(target=lambda: results.append(pipeline.process_clip(clip, dry_run=dry_run)))
        worker.start()
        worker.join(timeout=0.5)
        assert worker.is_alive() and results == []  # waiting for the lock
        assert clip.exists() and companies_files() == []
    finally:
        holder.stdin.close()
        holder.wait(timeout=5)
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert results[0].posting.outcome == "written"


def test_run_inbox_waits_for_another_process_holding_the_file_lock(scout_paths):
    put(load_fixture("ashby-applied"))
    holder = hold_lock()
    try:
        worker = threading.Thread(target=pipeline.run_inbox)
        worker.start()
        worker.join(timeout=0.5)
        assert worker.is_alive()
    finally:
        holder.stdin.close()
        holder.wait(timeout=5)
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert companies_files() == ["nimbulon/senior-applied-ml-engineer/job-description.md"]


def test_file_lock_is_released_after_each_call(scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    pipeline.run_inbox()
    with open(paths.PIPELINE_LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if still held


def test_file_lock_is_taken_inside_the_thread_lock(scout_paths):
    with pipeline.LOCK:
        worker = threading.Thread(target=pipeline.run_inbox)
        worker.start()
        worker.join(timeout=0.3)
        assert worker.is_alive()
        with open(paths.PIPELINE_LOCK, "a") as f:  # free: the worker waits for LOCK first
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
    worker.join(timeout=10)
    assert not worker.is_alive()


def test_missing_clips_folder_is_created_for_the_lock(scout_paths):
    import shutil

    shutil.rmtree(paths.CLIPS)
    assert pipeline.run_inbox().results == []
    assert paths.PIPELINE_LOCK.is_file()


# --- the shared folder -----------------------------------------------------

SHARED_PATH = "shared/nimbulon/senior-applied-ml-engineer/job-description.md"


@pytest.fixture
def shared(scout_paths, monkeypatch):
    """`output.dir` set to `tmp_path/shared`, outside the scout folder (`paths.ROOT` = `tmp_path/root`)."""
    root = scout_paths / "root"
    root.mkdir()
    monkeypatch.setattr(paths, "ROOT", root)
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["output"] = {"dir": str(scout_paths / "shared")}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    return scout_paths / "shared"


def take(src: Path, dest: Path) -> None:
    """Move src (in the shared folder) to dest (on the consumer's side). Safe to rerun."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)                 # atomic; fails if dest exists
    except FileExistsError:
        if not os.path.samefile(src, dest):
            raise                          # another file is there: stop and report, don't overwrite
    os.unlink(src)                         # finish the move


def test_writes_into_the_configured_folder(shared, scout_paths):
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "written"
    assert out.posting.path == SHARED_PATH
    assert (scout_paths / SHARED_PATH).read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()
    assert companies_files() == []
    assert out.clip == f"clips/done/{clip.name}"

    again = pipeline.process_clip(put(load_fixture("ashby-applied"), "20261203-000000-again.json"))
    assert again.posting.outcome == "already"
    assert again.posting.path == SHARED_PATH


def test_relative_output_dir_is_in_the_scout_folder(scout_paths):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["output"] = {"dir": "postings"}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    out = pipeline.process_clip(put(load_fixture("ashby-applied")))
    assert out.posting.path == "postings/nimbulon/senior-applied-ml-engineer/job-description.md"
    assert (scout_paths / out.posting.path).is_file()


def test_without_the_setting_the_path_is_unchanged(scout_paths):
    out = pipeline.process_clip(put(load_fixture("ashby-applied")))
    assert out.posting.path == APPLIED_PATH
    assert not (scout_paths / "shared").exists()


def test_broken_output_section_leaves_the_clip_in_the_inbox(scout_paths):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["output"] = {"dir": ""}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "error"
    assert out.posting.reason.startswith(f"config error: {paths.CONFIG}: output.dir")
    assert clip.exists()
    summary = pipeline.run_inbox()
    assert [r.posting.outcome for r in summary.results] == ["error"]
    assert clip.exists()


def test_refused_output_dir_keeps_the_clip_and_prunes_nothing(scout_paths):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["output"] = {"dir": "."}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    empty = scout_paths / "a" / "b"
    empty.mkdir(parents=True)
    clip = put(load_fixture("ashby-applied"))
    out = pipeline.process_clip(clip)
    assert out.posting.outcome == "error"
    assert out.posting.reason.startswith(f"config error: {paths.CONFIG}: output.dir")
    assert [r.posting.outcome for r in pipeline.run_inbox().results] == ["error"]
    assert clip.exists()
    assert empty.is_dir()
    assert not (scout_paths / "nimbulon").exists()


def test_taken_posting_folders_are_pruned_on_the_next_run_inbox(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    assert (shared / "nimbulon" / "senior-applied-ml-engineer").is_dir()
    assert pipeline.run_inbox().results == []
    assert not (shared / "nimbulon").exists()
    assert shared.is_dir()  # the output folder itself stays, empty
    assert list(shared.iterdir()) == []


def test_taken_posting_folders_are_pruned_after_the_next_write(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    out = pipeline.process_clip(put(load_fixture("pages/ashby-review")))
    assert out.posting.outcome == "written"
    assert not (shared / "nimbulon").exists()
    assert (scout_paths / out.posting.path).is_file()


def test_dry_run_prunes_nothing(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    pipeline.run_inbox(dry_run=True)
    assert (shared / "nimbulon" / "senior-applied-ml-engineer").is_dir()


def test_same_title_after_a_take_goes_to_the_plain_folder(shared, scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    other = with_key(stored, "abcdef0123456789")
    out = pipeline.process_clip(put(other))
    assert out.posting.outcome == "written"
    assert out.posting.path == SHARED_PATH  # no -abcdef suffix
    assert 'scout_key: "abcdef0123456789"' in (scout_paths / SHARED_PATH).read_text(encoding="utf-8")


def test_same_title_after_a_take_and_prune_goes_to_the_plain_folder(shared, scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    pipeline.run_inbox()
    out = pipeline.process_clip(put(with_key(stored, "abcdef0123456789")))
    assert out.posting.path == SHARED_PATH


def test_company_folder_holding_another_posting_stays(shared, scout_paths):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    suffixed = pipeline.process_clip(put(with_key(stored, "abcdef0123456789"))).posting.path
    take(scout_paths / SHARED_PATH, scout_paths / "consumer" / "job-description.md")
    pipeline.run_inbox()
    assert not (shared / "nimbulon" / "senior-applied-ml-engineer").exists()
    assert (scout_paths / suffixed).is_file()
    assert sorted(p.name for p in (shared / "nimbulon").iterdir()) == ["senior-applied-ml-engineer-abcdef"]


def test_folder_holding_only_a_tmp_stays(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    file = scout_paths / SHARED_PATH
    take(file, scout_paths / "consumer" / "job-description.md")
    leftover = file.with_name(file.name + ".tmp")  # left by a crash in the middle of a write
    leftover.write_text("half", encoding="utf-8")
    pipeline.run_inbox()
    assert leftover.read_text(encoding="utf-8") == "half"


def test_prune_leaves_files_and_tolerates_vanished_folders(tmp_path, monkeypatch):
    out = tmp_path / "out"
    (out / "a" / "empty").mkdir(parents=True)
    (out / "b" / "full").mkdir(parents=True)
    (out / "b" / "full" / "x.md").write_text("x", encoding="utf-8")
    (out / "c" / "gone").mkdir(parents=True)
    (out / "stray.txt").write_text("x", encoding="utf-8")
    real_rmdir = os.rmdir

    def racing_rmdir(folder):
        if Path(folder).name == "gone":
            real_rmdir(folder)  # someone else got there first
        return real_rmdir(folder)

    monkeypatch.setattr(pipeline.os, "rmdir", racing_rmdir)
    pipeline._prune(out)
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*")) == [
        "b", "b/full", "b/full/x.md", "stray.txt",
    ]
    pipeline._prune(tmp_path / "missing")  # no output folder yet: nothing to do, no error


def test_file_vanishing_while_existing_key_reads_it_is_free(shared, scout_paths, monkeypatch):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    real = pipeline.existing_key

    def taken_meanwhile(file):
        take(file, scout_paths / "consumer" / "job-description.md")
        raise FileNotFoundError(file)

    monkeypatch.setattr(pipeline, "existing_key", taken_meanwhile)
    out = pipeline.process_clip(put(with_key(stored, "abcdef0123456789")))
    assert out.posting.outcome == "written", out.posting.reason
    assert out.posting.path == SHARED_PATH
    assert real(scout_paths / SHARED_PATH) == "abcdef0123456789"


def test_file_vanishing_before_the_read_is_free(shared, scout_paths, monkeypatch):
    stored = load_fixture("ashby-applied")
    pipeline.process_clip(put(stored))
    real = pipeline.existing_key

    def taken_first(file):
        take(file, scout_paths / "consumer" / "job-description.md")
        return real(file)  # the real read of a missing file: None

    monkeypatch.setattr(pipeline, "existing_key", taken_first)
    out = pipeline.process_clip(put(with_key(stored, "abcdef0123456789")))
    assert out.posting.outcome == "written", out.posting.reason
    assert out.posting.path == SHARED_PATH


# --- taking a file: a safe move by another program -------------------------------------------------------------------


def test_take_moves_a_ready_file(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    src = scout_paths / SHARED_PATH
    dest = scout_paths / "consumer" / "nimbulon" / "job-description.md"
    take(src, dest)
    assert not src.exists()
    assert dest.read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()


def test_take_is_safe_to_rerun_after_a_stop_between_link_and_unlink(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    src = scout_paths / SHARED_PATH
    dest = scout_paths / "consumer" / "nimbulon" / "job-description.md"
    dest.parent.mkdir(parents=True)
    os.link(src, dest)  # the stop: linked, not yet unlinked
    take(src, dest)
    assert not src.exists()
    assert dest.read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()


def test_take_refuses_to_overwrite_a_different_file(shared, scout_paths):
    pipeline.process_clip(put(load_fixture("ashby-applied")))
    src = scout_paths / SHARED_PATH
    dest = scout_paths / "consumer" / "nimbulon" / "job-description.md"
    dest.parent.mkdir(parents=True)
    dest.write_text("the consumer's own file\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        take(src, dest)
    assert src.read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()
    assert dest.read_text(encoding="utf-8") == "the consumer's own file\n"
