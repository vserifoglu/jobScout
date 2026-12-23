"""`scout status`, `scout xpi`, the Makefile's dry runs, and the real `make check-live`
recipe against a throwaway server with stub `systemctl`/`journalctl`. All on temp copies."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from scout import cli, paths

ROOT = Path(__file__).resolve().parent.parent


def test_status_with_no_server_says_down(scout_paths, monkeypatch, capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    monkeypatch.setattr(paths, "PORT", free)
    monkeypatch.setattr("scout.status._service_line", lambda: "inactive")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "server:         down" in out
    assert "postings:       0" in out


def test_status_survives_missing_folders(scout_paths, monkeypatch, capsys):
    import shutil

    shutil.rmtree(paths.CLIPS)
    shutil.rmtree(paths.COMPANIES)
    paths.MANIFEST.unlink()
    monkeypatch.setattr(paths, "PORT", 1)
    monkeypatch.setattr("scout.status._service_line", lambda: "unknown")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "add-on version: unknown" in out


def test_xpi_has_manifest_and_content_but_no_readme(scout_paths, capsys):
    assert cli.main(["xpi"]) == 0
    version = json.loads(paths.MANIFEST.read_text(encoding="utf-8"))["version"]
    target = paths.DIST / f"scout-clipper-{version}.xpi"
    names = zipfile.ZipFile(target).namelist()
    assert "manifest.json" in names
    assert "content.js" in names
    assert "options.html" in names
    assert "options.js" in names
    assert "LICENSE" in names
    assert not any(n.endswith((".md",)) for n in names)
    assert any(n.startswith("protocol/") for n in names)
    assert (paths.EXTENSION / "tests").is_dir()
    assert not any("tests/" in n or n.endswith(".test.js") or n == "fakes.js" for n in names)


def test_make_install_service_dry_run():
    out = subprocess.run(["make", "-n", "install-service"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert f'-m scout.unit "{ROOT}" ' in out
    assert "job-searches" not in out and "disable" not in out
    assert "systemctl --user daemon-reload" in out
    assert "systemctl --user enable --now scout.service" in out


def test_make_check_live_dry_run_has_every_live_check():
    # PORT is given: without a config.json the port comes from nowhere (check-live then fails, saying why)
    out = subprocess.run(["make", "-n", "check-live", "SERVICE=test-scout.service", "PORT=8765"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "systemctl --user is-active test-scout.service" in out
    assert "journalctl --user -u test-scout.service -n 30 --no-pager" in out
    assert "Traceback" in out
    for key in ("runs", "removed", "cadence", "cadenceAt"):
        assert f'"{key}"' in out
    # Every request gives up after 10 s and goes to 127.0.0.1 with the server's Host header.
    curls = [line for line in out.splitlines() if "curl " in line]
    assert len(curls) == 3
    for line in curls:
        assert "--max-time 10" in line and "-H 'Host: localhost:8765'" in line and "http://127.0.0.1:8765/" in line
    # The journal is captured first and its own exit status is tested, not grep's.
    assert "if ! journal=$(journalctl --user -u test-scout.service -n 30 --no-pager)" in out
    assert "--no-pager | grep" not in out
    # The /progress parse can't print a traceback.
    assert 'python3 -I -c "$PROGRESS_PY"' in out and "2>/dev/null" in out


def test_make_check_live_defaults_to_scout_service():
    out = subprocess.run(["make", "-n", "check-live"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "systemctl --user is-active scout.service" in out
    assert "journalctl --user -u scout.service -n 30 --no-pager" in out


# -- the real check-live recipe, against a throwaway server and stub systemctl/journalctl --

PAGE = b"<!doctype html>\n<title>searches</title>\n<p>page</p>\n"
PROGRESS = {"runs": {"a": [1], "b": [2]}, "removed": ["x"], "cadence": 3, "cadenceAt": ""}


class FakeLive:
    """What the throwaway server answers; each test changes one thing."""

    def __init__(self):
        self.page = PAGE
        self.progress = json.dumps(PROGRESS).encode()
        self.health = json.dumps({"ok": True, "protocol": 1}).encode()


@pytest.fixture
def fake_server():
    """A server on 127.0.0.1, port 0, that answers /, /progress, /health from a `FakeLive`."""
    live = FakeLive()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = {"/": live.page, "/progress": live.progress, "/health": live.health}.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield srv.server_address[1], live
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


@pytest.fixture
def live_env(tmp_path):
    """A temp ROOT with searches.html, and stub systemctl/journalctl first on PATH.

    Returns a dict the test edits before calling `run_check_live`: `state` and
    `systemctl_exit` (what `systemctl --user is-active` prints and returns), `journal` and
    `journal_exit` (what `journalctl` prints and returns). The stubs log their arguments.
    """
    root = tmp_path / "root"
    root.mkdir()
    (root / "searches.html").write_bytes(PAGE)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    return {
        "tmp": tmp_path,
        "root": root,
        "bin": bin_dir,
        "state": "active",
        "systemctl_exit": 0,
        "journal": "Dec 02 scout[1]: started\n",
        "journal_exit": 0,
    }


def _stub(path: Path, log: Path, out: str, code: int) -> None:
    out_file = path.with_suffix(".out")
    out_file.write_text(out, encoding="utf-8")
    path.write_text(f'#!/bin/sh\necho "$0 $*" >> "{log}"\ncat "{out_file}"\nexit {code}\n', encoding="utf-8")
    path.chmod(0o755)


def run_check_live(env, port):
    log = env["tmp"] / "calls.log"
    state = env["state"] + "\n" if env["state"] else ""
    _stub(env["bin"] / "systemctl", log, state, env["systemctl_exit"])
    _stub(env["bin"] / "journalctl", log, env["journal"], env["journal_exit"])
    path = f"{env['bin']}{os.pathsep}{os.environ['PATH']}"
    started = time.monotonic()
    result = subprocess.run(
        ["make", "-s", "-f", str(ROOT / "Makefile"), "check-live",
         f"ROOT={env['root']}", f"PORT={port}", "SERVICE=test-scout.service"],
        cwd=env["tmp"], env={**os.environ, "PATH": path}, capture_output=True, text=True, timeout=60,
    )
    result.seconds = time.monotonic() - started
    result.calls = log.read_text(encoding="utf-8") if log.exists() else ""
    return result


def test_check_live_all_good(live_env, fake_server):
    port, _ = fake_server
    r = run_check_live(live_env, port)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    assert r.stdout.count("ok   ") == 5
    sha = hashlib.sha256(json.dumps(PROGRESS).encode()).hexdigest()
    assert f"ok   GET /progress: runs=2 removed=1 cadence=3 cadenceAt=\"\" sha256={sha}" in r.stdout
    assert f"sha256={hashlib.sha256(PAGE).hexdigest()}" in r.stdout
    # The stubs ran, with the arguments of the live check; nothing real was called.
    assert f"{live_env['bin']}/systemctl --user is-active test-scout.service" in r.calls
    assert f"{live_env['bin']}/journalctl --user -u test-scout.service -n 30 --no-pager" in r.calls


def test_check_live_against_the_real_server(live_env, scout_paths):
    """The real `scout serve` (Host gate and all) passes the check."""
    from scout.server import Server

    (live_env["root"] / "searches.html").write_bytes(paths.SEARCH_PAGE.read_bytes())
    srv = Server(0)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        r = run_check_live(live_env, srv.server_address[1])
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout


def test_check_live_journalctl_failing_is_a_failure(live_env, fake_server):
    live_env["journal"] = ""
    live_env["journal_exit"] = 1
    r = run_check_live(live_env, fake_server[0])
    assert r.returncode != 0
    assert "FAIL cannot read the journal of test-scout.service" in r.stdout
    assert "no Traceback" not in r.stdout


def test_check_live_traceback_in_journal(live_env, fake_server):
    live_env["journal"] = "Dec 02 scout[1]: Traceback (most recent call last):\n  File x\nValueError\n"
    r = run_check_live(live_env, fake_server[0])
    assert r.returncode != 0
    assert "FAIL the last 30 journal lines have a Traceback" in r.stdout


@pytest.mark.parametrize(("state", "code"), [("inactive", 3), ("failed", 3), ("", 1)])
def test_check_live_service_not_active(live_env, fake_server, state, code):
    live_env["state"] = state
    live_env["systemctl_exit"] = code
    r = run_check_live(live_env, fake_server[0])
    assert r.returncode != 0
    assert "FAIL test-scout.service is" in r.stdout


def test_check_live_page_differs(live_env, fake_server):
    port, live = fake_server
    live.page = PAGE + b"<!-- changed -->\n"
    r = run_check_live(live_env, port)
    assert r.returncode != 0
    assert "FAIL GET / differs from searches.html" in r.stdout


def test_check_live_without_a_search_page_skips_it(live_env, fake_server):
    """A new install has no searches.html, and the server answers 404 for it."""
    port, live = fake_server
    (live_env["root"] / "searches.html").unlink()
    live.page = None
    r = run_check_live(live_env, port)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "skip GET /: there is no searches.html" in r.stdout
    assert "FAIL" not in r.stdout and r.stdout.count("ok   ") == 4


@pytest.mark.parametrize("key", ["runs", "removed", "cadence", "cadenceAt"])
def test_check_live_progress_missing_a_key(live_env, fake_server, key):
    port, live = fake_server
    live.progress = json.dumps({k: v for k, v in PROGRESS.items() if k != key}).encode()
    r = run_check_live(live_env, port)
    assert r.returncode != 0
    assert "FAIL GET /progress is not a JSON object with runs, removed, cadence, cadenceAt" in r.stdout
    assert "most recent call last" not in r.stdout + r.stderr


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b""])
def test_check_live_progress_not_an_object(live_env, fake_server, body):
    port, live = fake_server
    live.progress = body
    r = run_check_live(live_env, port)
    assert r.returncode != 0
    assert "FAIL GET /progress" in r.stdout
    assert "most recent call last" not in r.stdout + r.stderr


@pytest.mark.parametrize("body", [b'{"ok": false}', b'{"ok": "true"}', b"[]", b"oops"])
def test_check_live_health_not_ok(live_env, fake_server, body):
    port, live = fake_server
    live.health = body
    r = run_check_live(live_env, port)
    assert r.returncode != 0
    assert 'FAIL GET /health is not "ok": true' in r.stdout
    assert "most recent call last" not in r.stdout + r.stderr


def test_check_live_server_down_fails_quickly(live_env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    r = run_check_live(live_env, free)
    assert r.returncode != 0
    for path in ("/", "/progress", "/health"):
        assert f"FAIL GET {path} did not answer" in r.stdout
    assert r.seconds < 10


def test_make_help_lists_parse_and_is_default():
    out = subprocess.run(["make"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "parse" in out and "install-service" in out


# -- `scout serve`: --port wins; else server.port; a broken config is one warning --

def set_server_port(port):
    cfg = json.loads(paths.CONFIG.read_text(encoding="utf-8"))
    cfg["server"] = {"port": port}
    paths.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")


@pytest.fixture
def served(monkeypatch):
    """Records the port `scout serve` would listen on, instead of serving."""
    from scout import server

    calls = []
    monkeypatch.setattr(server, "serve", lambda port=None: calls.append(port))
    return calls


def test_serve_default_port_is_8765(scout_paths, served):
    assert cli.main(["serve"]) == 0
    assert served == [8765]


def test_serve_uses_the_configured_port(scout_paths, served):
    set_server_port(9001)
    assert cli.main(["serve"]) == 0
    assert served == [9001]


def test_serve_port_flag_wins_over_the_config(scout_paths, served):
    set_server_port(9001)
    assert cli.main(["serve", "--port", "9002"]) == 0
    assert served == [9002]


def test_serve_port_flag_does_not_read_the_config(scout_paths, served):
    paths.CONFIG.write_text("{", encoding="utf-8")
    assert cli.main(["serve", "--port", "9002"]) == 0
    assert served == [9002]


@pytest.mark.parametrize("broken", ["{", '{"server": {"port": 80}}'])
def test_serve_broken_config_warns_and_uses_the_default_port(scout_paths, served, capsys, broken):
    paths.CONFIG.write_text(broken, encoding="utf-8")
    assert cli.main(["serve"]) == 0
    err = capsys.readouterr().err
    assert err.startswith("scout serve: using port 8765: ") and err.count("\n") == 1
    assert "Traceback" not in err and str(paths.CONFIG) in err
    assert served == [8765]


# -- make: PORT= wins, else server.port in config.json; a broken config fails check-live --

def make_with_home(home, *args, path=None):
    # Without the variables of an outer `make test`: with them, this make prints "Entering directory".
    outer = ("MAKELEVEL", "MAKEFLAGS", "MFLAGS")
    env = {k: v for k, v in os.environ.items() if k not in outer} | {"SCOUT_HOME": str(home)}
    if path is not None:
        env["PATH"] = path
    make = shutil.which("make")  # resolved now: `path` may leave no way to find it
    return subprocess.run([make, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


def test_make_check_live_uses_the_configured_port(scout_paths):
    set_server_port(9001)
    r = make_with_home(scout_paths, "-n", "check-live")
    assert r.returncode == 0, r.stderr
    assert "http://127.0.0.1:9001/" in r.stdout and "-H 'Host: localhost:9001'" in r.stdout
    assert "8765" not in r.stdout


def test_make_check_live_port_argument_wins_and_skips_the_config(scout_paths):
    paths.CONFIG.write_text("{", encoding="utf-8")  # broken: must not be read
    r = make_with_home(scout_paths, "-n", "check-live", "PORT=9100")
    assert r.returncode == 0, r.stderr
    assert "http://127.0.0.1:9100/" in r.stdout


def test_make_check_live_broken_config_fails_with_one_line(scout_paths, tmp_path):
    paths.CONFIG.write_text("{", encoding="utf-8")
    # An empty PATH: if the guard did not stop the recipe, no systemctl or curl could run here.
    empty = tmp_path / "empty"
    empty.mkdir()
    r = make_with_home(scout_paths, "check-live", path=str(empty))
    assert r.returncode != 0
    assert r.stdout == "" and r.stderr.count("FAIL ") == 1
    assert str(paths.CONFIG) in r.stderr and "Traceback" not in r.stderr


def test_make_help_and_default_never_read_the_config(scout_paths):
    paths.CONFIG.write_text("{", encoding="utf-8")
    r = make_with_home(scout_paths, "help")
    assert r.returncode == 0 and "check-live" in r.stdout and "FAIL" not in r.stderr


# -- make sign: it uploads to Mozilla, so no test ever gets as far as the upload --

def test_make_sign_without_keys_stops_first(tmp_path):
    # An empty PATH as well: without the check, nothing here could reach npx or the network.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AMO_JWT_", "WEB_EXT_"))}
    env["PATH"] = str(tmp_path)
    r = subprocess.run([shutil.which("make"), "sign"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0
    assert "set AMO_JWT_ISSUER and AMO_JWT_SECRET first" in r.stderr
    assert "npx" not in r.stdout + r.stderr


def test_make_sign_is_unlisted_and_never_shows_the_key():
    env = {**os.environ, "AMO_JWT_ISSUER": "issuer-value", "AMO_JWT_SECRET": "secret-value"}
    out = subprocess.run(["make", "-n", "sign"], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout
    assert "sign --channel=unlisted" in out
    assert "issuer-value" not in out and "secret-value" not in out and "--api-" not in out
