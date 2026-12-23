"""`SCOUT_HOME`: where the personal data lives (`scout/paths.py`), and the unit file that sets it.

`paths` reads the variable when it is imported, so these tests start new processes.
"""

import os
import subprocess
import sys

import pytest

from scout import config, paths, unit

PERSONAL = ("CLIPS", "INBOX", "DONE", "REJECTED", "FILTERED", "FILTER_LOG", "PIPELINE_LOCK", "COMPANIES",
            "SITES", "BANNED", "COMPANY_SITES", "CONFIG", "PROGRESS", "SEARCH_PAGE")
CODE = ("EXTENSION", "MANIFEST", "PROTOCOL_SCHEMAS", "DIST")


def run(args, scout_home, **env):
    environ = {k: v for k, v in os.environ.items() if k != "SCOUT_HOME"} | env
    if scout_home is not None:
        environ["SCOUT_HOME"] = scout_home
    return subprocess.run(args, cwd=paths.ROOT, env=environ, capture_output=True, text=True, timeout=60)


def python_paths(scout_home, **env) -> dict[str, str]:
    code = f"from scout import paths\nfor n in {('DATA', *PERSONAL, *CODE)!r}: print(n, getattr(paths, n))"
    out = run([sys.executable, "-I", "-c", code], scout_home, **env)
    assert out.returncode == 0, out.stderr
    return dict(line.split(" ", 1) for line in out.stdout.splitlines())


@pytest.mark.parametrize("value", [None, ""])
def test_unset_or_empty_is_the_scout_folder(value):
    got = python_paths(value)
    assert got["DATA"] == str(paths.ROOT)
    for name in (*PERSONAL, *CODE):
        assert got[name] == str(getattr(paths, name)), name


@pytest.mark.parametrize("value", ["{tmp}/data", "~/data"])
def test_set_moves_the_personal_data_only(tmp_path, value):
    got = python_paths(value.format(tmp=tmp_path), HOME=str(tmp_path))
    data = tmp_path / "data"
    assert got["DATA"] == str(data)
    for name in PERSONAL:
        assert got[name] == str(data / getattr(paths, name).relative_to(paths.ROOT)), name
    for name in CODE:
        assert got[name] == str(getattr(paths, name)), name


@pytest.mark.parametrize("value", ["data", "./data", "~no-such-user-here/data"])
def test_relative_is_one_line_and_no_traceback(value):
    out = run([sys.executable, "-I", "-m", "scout", "parse", "--dry-run"], value)
    assert out.returncode == 1
    assert out.stdout == ""
    assert out.stderr == f"scout: SCOUT_HOME must be an absolute path or start with ~, not {value!r}\n"


def listing():
    """Every file and folder of the repo, with its modification time."""
    skip = {".git", ".venv", ".pytest_cache", "__pycache__"}
    found = {}
    for folder, dirs, files in os.walk(paths.ROOT):
        dirs[:] = [d for d in dirs if d not in skip]
        for name in (*dirs, *files):
            path = os.path.join(folder, name)
            found[path] = os.lstat(path).st_mtime_ns if name in files else None
    return found


def test_a_run_on_an_empty_folder_touches_nothing_in_the_repo(tmp_path):
    before = listing()
    out = run([sys.executable, "-I", "-m", "scout", "parse", "--dry-run"], str(tmp_path), HOME=str(tmp_path / "home"))
    assert out.returncode == 0, out.stderr
    assert listing() == before
    assert (tmp_path / "clips" / "pipeline.lock").is_file()


def test_relative_output_dir_is_under_the_data_folder(scout_paths, monkeypatch):
    monkeypatch.setattr(paths, "DATA", scout_paths / "data")
    cfg = config.load().model_copy(update={"output": config.OutputConfig(dir="postings")})
    assert config.output_dir(cfg) == scout_paths / "data" / "postings"


@pytest.mark.parametrize("value", [".", ".."])
def test_output_dir_refuses_the_data_folder_and_above(scout_paths, monkeypatch, value):
    monkeypatch.setattr(paths, "ROOT", scout_paths / "code")
    monkeypatch.setattr(paths, "DATA", scout_paths / "u" / "data")
    cfg = config.load().model_copy(update={"output": config.OutputConfig(dir=value)})
    with pytest.raises(config.ConfigError, match=r"(is|holds) the data folder \(SCOUT_HOME\)"):
        config.output_dir(cfg)


def write_unit(tmp_path, scout_home):
    target = tmp_path / "units" / "scout.service"
    out = run(["make", "-s", "write-unit", f"UNIT={target}"], scout_home)
    return out, target


def todays_unit() -> bytes:
    """What the Makefile's `sed` wrote before `SCOUT_HOME`."""
    return (paths.ROOT / "deploy" / "scout.service.in").read_bytes().replace(b"@ROOT@", str(paths.ROOT).encode())


@pytest.mark.parametrize("value", [None, ""])
def test_unit_without_scout_home_is_unchanged(tmp_path, value):
    out, target = write_unit(tmp_path, value)
    assert out.returncode == 0, out.stderr
    assert target.read_bytes() == todays_unit()


def test_unit_with_scout_home_adds_one_line(tmp_path):
    out, target = write_unit(tmp_path, f'{tmp_path}/my data 100% "x"')
    assert out.returncode == 0, out.stderr
    line = f'Environment="SCOUT_HOME={tmp_path}/my data 100%% \\"x\\""\n'.encode()
    assert target.read_bytes() == todays_unit().replace(b"[Service]\n", b"[Service]\n" + line)


@pytest.mark.parametrize("value", ["relative", "/tmp/two\nlines"])
def test_unit_refuses_a_bad_value_and_keeps_the_old_file(tmp_path, value):
    (tmp_path / "units").mkdir()
    (tmp_path / "units" / "scout.service").write_text("old")
    out, target = write_unit(tmp_path, value)
    assert out.returncode != 0
    assert "SCOUT_HOME" in out.stderr and "Traceback" not in out.stderr
    assert target.read_text() == "old"


def test_environment_line_escapes_backslashes():
    assert unit.environment_line("/a\\b") == 'Environment="SCOUT_HOME=/a\\\\b"'
