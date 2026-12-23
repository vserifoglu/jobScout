"""`make setup`'s copy of the example settings (`scout/setup.py`), in temporary folders only."""

import json
import subprocess

import pytest

from scout import config, paths, setup

NAMES = ("config.json", "sites/job-sites.txt", "sites/banned-sites.txt", "sites/company-sites.txt")


@pytest.fixture
def data(tmp_path, monkeypatch):
    """An empty data folder, with the real examples as the source."""
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(paths, "DATA", folder)
    monkeypatch.setattr(paths, "CONFIG", folder / "config.json")
    return folder


def snapshot(folder):
    return {name: (folder / name).read_bytes() for name in NAMES if (folder / name).exists()}


def test_copies_every_example_into_an_empty_folder(data, capsys):
    setup.main()
    for name in NAMES:
        assert (data / name).read_bytes() == (paths.EXAMPLES / name).read_bytes(), name
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"copied {data / name}" for name in NAMES]


def test_second_run_changes_nothing_and_prints_nothing(data, capsys):
    setup.main()
    before = snapshot(data)
    mtimes = {name: (data / name).stat().st_mtime_ns for name in NAMES}
    capsys.readouterr()
    setup.main()
    assert snapshot(data) == before
    assert {name: (data / name).stat().st_mtime_ns for name in NAMES} == mtimes
    assert capsys.readouterr().out == ""


def test_never_overwrites_an_existing_file(data, capsys):
    (data / "config.json").write_text('{"parse": "mine"}\n', encoding="utf-8")
    (data / "sites").mkdir()
    (data / "sites" / "job-sites.txt").write_text("my.site\n", encoding="utf-8")
    copied = setup.copy_missing(data, paths.EXAMPLES)
    assert (data / "config.json").read_text(encoding="utf-8") == '{"parse": "mine"}\n'
    assert (data / "sites" / "job-sites.txt").read_text(encoding="utf-8") == "my.site\n"
    assert [p.name for p in copied] == ["banned-sites.txt", "company-sites.txt"]


def test_copied_config_loads_with_the_filter_off(data):
    setup.main()
    cfg = config.load()
    assert cfg.parse.guard_patterns
    assert cfg.filter is not None and cfg.filter.enabled is False


def test_example_company_list_has_no_entry_of_its_own():
    text = (paths.EXAMPLES / "sites" / "company-sites.txt").read_text(encoding="utf-8")
    assert all(line.startswith("#") or not line.strip() for line in text.splitlines())


def test_make_setup_runs_the_copy():
    out = subprocess.run(["make", "-n", "setup"], cwd=paths.ROOT, capture_output=True, text=True, check=True).stdout
    assert "-m scout.setup" in out
