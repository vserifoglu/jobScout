"""`scout status`'s postings line (`scout/status.py`): the output folder and its ready files."""

import json
import shutil

from scout import paths, status


def set_output(output_dir):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["output"] = {"dir": str(output_dir)}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")


def posting(folder, company, title, name=paths.OUTPUT_NAME):
    (folder / company / title).mkdir(parents=True, exist_ok=True)
    (folder / company / title / name).write_text("---\n", encoding="utf-8")


def test_default_folder_and_count(scout_paths):
    posting(paths.COMPANIES, "nimbulon", "engineer")
    posting(paths.COMPANIES, "nimbulon", "engineer-abcdef")
    assert status._postings_line() == f"2 waiting in {scout_paths / 'companies'}"


def test_configured_folder_counts_only_ready_files(scout_paths):
    shared = scout_paths / "shared"
    set_output(shared)
    posting(shared, "acme", "dev")
    posting(shared, "acme", "ops", name=paths.OUTPUT_NAME + ".tmp")  # a write in progress
    posting(paths.COMPANIES, "old", "one")  # the default folder no longer counts
    assert status._postings_line() == f"1 waiting in {shared}"


def test_empty_folder(scout_paths):
    shared = scout_paths / "shared"
    shared.mkdir()
    set_output(shared)
    assert status._postings_line() == f"0 waiting in {shared}"


def test_missing_folder(scout_paths):
    shutil.rmtree(paths.COMPANIES)
    assert status._postings_line() == f"0 waiting in {paths.COMPANIES}"
    set_output(scout_paths / "nowhere")
    assert status._postings_line() == f"0 waiting in {scout_paths / 'nowhere'}"


def test_broken_config_is_reported_not_raised(scout_paths):
    paths.CONFIG.write_text("{", encoding="utf-8")
    line = status._postings_line()
    assert line.startswith(f"unknown ({paths.CONFIG}: ")
    assert "\n" not in line


def test_status_lines_show_the_postings_line(scout_paths, monkeypatch):
    monkeypatch.setattr(status, "_server_line", lambda: "down")
    monkeypatch.setattr(status, "_service_line", lambda: "inactive")
    posting(paths.COMPANIES, "nimbulon", "engineer")
    assert f"postings:       1 waiting in {paths.COMPANIES}" in status.lines()


def test_server_line_asks_the_configured_port(scout_paths, monkeypatch):
    asked = []

    def down(url, timeout=None):
        asked.append(url)
        raise OSError("refused")

    monkeypatch.setattr("urllib.request.urlopen", down)
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["server"] = {"port": 9001}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
    assert status._server_line() == "down"
    assert asked == ["http://localhost:9001/health"]


def test_broken_config_keeps_every_status_line_on_the_default_port(scout_paths, monkeypatch):
    asked = []

    def down(url, timeout=None):
        asked.append(url)
        raise OSError("refused")

    monkeypatch.setattr("urllib.request.urlopen", down)
    monkeypatch.setattr(status, "_service_line", lambda: "inactive")
    paths.CONFIG.write_text("{", encoding="utf-8")
    lines = status.lines()
    assert len(lines) == 7
    assert lines[0] == "server:         down"
    assert asked == ["http://localhost:8765/health"]
    assert lines[5].startswith("postings:       unknown (")
