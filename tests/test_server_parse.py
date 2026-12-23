"""`scout/server.py` parses each clip right after saving it, and sweeps the inbox on start.

The server runs in a thread on a free port (never 8765) with every path in tmp_path
(`scout_paths`). The Ashby and Lever clips come from the fixtures (untrusted job-page data,
loaded with `load_fixture`); the other clips are hand-made.
"""

import http.client
import json
import logging
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from conftest import FIXTURES, load_fixture
from scout import paths, pipeline
from scout import server as server_module
from scout.protocol import ClipResult, Health, StoredClip
from scout.server import Server

APPLIED_PATH = "companies/nimbulon/senior-applied-ml-engineer/job-description.md"
UNKNOWN = "https://acme.unknown-ats.example/careers/42"
CLIP_HEADERS = {"Content-Type": "application/json", "X-Scout": "clip"}


@pytest.fixture
def server(scout_paths):
    """Yields `(port, host_header)`."""
    srv = Server(0)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield port, f"localhost:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.INFO, logger="scout.server")
    return caplog


def request(server, method, path, body=None, headers=None):
    """One HTTP request; returns (status, body bytes)."""
    port, host = server
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.request(method, path, body=body, headers={"Host": host, **(headers or {})})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def post(server, body) -> ClipResult:
    raw = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
    status, data = request(server, "POST", "/clip", raw, CLIP_HEADERS)
    assert status == 200, data
    return ClipResult.model_validate_json(data)


def at_received_time(monkeypatch, stored: StoredClip):
    """Make the server stamp the clip with the fixture's `received_at` (it ends up as `saved_at`)."""
    when = stored.received_at

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.combine(when.date(), when.time(), when.tzinfo)

        def astimezone(self, tz=None):
            return self if tz is None else super().astimezone(tz)

    monkeypatch.setattr(server_module, "datetime", Fixed)


def applied_body(url: str | None = None) -> str:
    clip = load_fixture("ashby-applied").clip
    if url is not None:
        clip = clip.model_copy(update={"url": url})
    return clip.model_dump_json()


def lever_clip(**changes) -> dict:
    """A hand-made clip whose title and company are on the page (written as a posting)."""
    d = {
        "protocol": 1,
        "url": "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666",
        "page_title": "Engineer - Acme",
        "referrer": "https://www.google.com/",
        "trigger": "auto",
        "captured_at": "2026-12-02T09:30:00.123Z",
        "job_postings": [{"@type": "JobPosting", "title": "Engineer", "hiringOrganization": {"name": "Acme"}}],
        "page_text": "Engineer at Acme. We build things and ship them every week.\n" * 10,
    }
    d.update(changes)
    return d


def unknown_ats_clip() -> dict:
    """A careers page on a host the URL rules don't know, without JSON-LD: no company name."""
    with paths.SITES.open("a", encoding="utf-8") as f:
        f.write("acme.unknown-ats.example\n")
    return lever_clip(url=UNKNOWN, job_postings=[])


def names(folder):
    return sorted(p.name for p in folder.iterdir())


# ---- POST /clip parses ---------------------------------------------------------------


def test_ashby_applied_is_saved_and_written(server, scout_paths, monkeypatch, logs):
    at_received_time(monkeypatch, load_fixture("ashby-applied"))
    res = post(server, applied_body())
    assert res.status == "saved"
    name = res.file.removeprefix("clips/inbox/")
    assert res.file == f"clips/inbox/{name}"
    p = res.posting
    assert (p.outcome, p.path, p.title, p.company, p.flags, p.reason) == (
        "written", APPLIED_PATH, "Senior Applied ML Engineer", "Nimbulon", [], None
    )
    assert (scout_paths / APPLIED_PATH).read_bytes() == (FIXTURES / "ashby-applied.expected.md").read_bytes()
    assert names(paths.INBOX) == []
    assert names(paths.DONE) == [name]
    url = load_fixture("ashby-applied").clip.url
    assert logs.messages == [f"saved {res.file} {url}", f"posting written {APPLIED_PATH}"]


def test_same_posting_with_another_utm_is_duplicate(server, monkeypatch):
    at_received_time(monkeypatch, load_fixture("ashby-applied"))
    url = load_fixture("ashby-applied").clip.url
    assert post(server, applied_body()).posting.outcome == "written"
    res = post(server, applied_body(f"{url}?utm_source=google&utm_medium=x"))
    assert (res.status, res.file, res.posting) == ("duplicate", None, None)
    assert len(names(paths.DONE)) == 1


def test_not_listed_has_no_posting(server):
    res = post(server, lever_clip(url="https://www.youtube.com/watch?v=1"))
    assert (res.status, res.posting) == ("not-listed", None)


def test_unknown_site_without_job_data_is_rejected(server, logs):
    res = post(server, unknown_ats_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "rejected"
    assert res.posting.reason.startswith("no company name")
    assert res.posting.path is None
    name = res.file.removeprefix("clips/inbox/")
    stem = name.removesuffix(".json")
    assert names(paths.REJECTED) == sorted([name, f"{stem}.reason.txt"])
    assert names(paths.INBOX) == []
    assert logs.messages[-1] == f"posting rejected clips/rejected/{name} {res.posting.reason}"


def test_pipeline_raising_still_saves(server, monkeypatch, logs):
    def boom(path, **kwargs):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(pipeline, "process_clip", boom)
    res = post(server, lever_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "error"
    assert res.posting.reason == "internal error: RuntimeError: parser exploded"
    assert (paths.CLIPS.parent / res.file).is_file()  # the save stands
    StoredClip.model_validate_json((paths.CLIPS.parent / res.file).read_bytes())
    errors = [r for r in logs.records if r.levelno == logging.ERROR]
    assert any(r.exc_info for r in errors)  # the traceback, at ERROR
    assert errors[-1].getMessage() == f"posting error {res.file} {res.posting.reason}"


def test_crash_inside_the_pipeline_is_error_not_rejected(server, monkeypatch):
    def broken_render(*args, **kwargs):
        raise ValueError("render bug")

    monkeypatch.setattr(pipeline, "render", broken_render)
    res = post(server, lever_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "error"
    assert res.posting.reason == "internal error: ValueError: render bug"
    assert (paths.REJECTED / res.file.removeprefix("clips/inbox/")).is_file()  # the pipeline's own rule


def test_broken_parser_module_keeps_everything_else_working(server, scout_paths, monkeypatch):
    monkeypatch.setitem(sys.modules, "scout.pipeline", None)  # `import scout.pipeline` now fails
    res = post(server, lever_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "error"
    assert res.posting.reason.startswith("parser unavailable: ")
    assert (paths.CLIPS.parent / res.file).is_file()

    status, page = request(server, "GET", "/")
    assert status == 200
    assert page == (scout_paths / "searches.html").read_bytes()
    status, data = request(server, "GET", "/health")
    assert status == 200
    assert Health.model_validate_json(data).inbox == 1
    status, data = request(server, "GET", "/progress")
    assert status == 200
    assert set(json.loads(data)) == {"runs", "removed", "cadence", "cadenceAt"}


PARSER_MODULES = ("scout.parse", "scout.pipeline", "scout.extract", "scout.render", "scout.flags",
                  "scout.check", "scout.htmlmd", "scout.posting", "scout.slug", "scout.sources")


def run_python(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                          cwd=FIXTURES.parent.parent, timeout=60)


@pytest.mark.parametrize("module", ["scout.server", "scout.cli"])
def test_server_path_does_not_import_the_parser(module):
    """`scout serve` runs `scout.__main__` -> `scout.cli` -> `scout.server`: no parser module on the way."""
    out = run_python(f"import json, sys, {module}; print(json.dumps(sorted(sys.modules)))")
    assert out.returncode == 0, out.stderr
    loaded = set(json.loads(out.stdout))
    assert module in loaded
    assert loaded.isdisjoint(PARSER_MODULES)


def test_scout_serve_starts_with_the_parser_unimportable():
    """`python -I -m scout serve --help` through `scout.__main__`, with every parser module blocked."""
    code = (
        "import runpy, sys\n"
        f"for m in {PARSER_MODULES!r}: sys.modules[m] = None\n"
        "sys.argv = ['scout', 'serve', '--help']\n"
        "runpy.run_module('scout', run_name='__main__', alter_sys=True)\n"
    )
    out = run_python(code)
    assert out.returncode == 0, out.stderr
    assert "--port" in out.stdout


def test_page_text_is_never_logged(server, logs):
    marker = "Zyxwvut-page-only-words"
    post(server, lever_clip(page_text=f"Engineer at Acme. {marker}\n" * 20))
    post(server, unknown_ats_clip() | {"page_text": f"Engineer at Acme. {marker}\n" * 20})
    assert len(logs.messages) == 4
    assert marker not in logs.text


# ---- the startup sweep parsed the clip between our save and our parse ------------------


def sweep_first(monkeypatch):
    """`process_clip` as if the startup sweep had parsed the inbox just before it."""
    real = pipeline.process_clip

    def raced(path, **kwargs):
        pipeline.run_inbox()
        return real(path, **kwargs)

    monkeypatch.setattr(pipeline, "process_clip", raced)


def test_clip_written_by_the_sweep_meanwhile_is_already(server, monkeypatch):
    at_received_time(monkeypatch, load_fixture("ashby-applied"))
    sweep_first(monkeypatch)
    res = post(server, applied_body())
    assert res.status == "saved"
    assert (res.posting.outcome, res.posting.path) == ("already", APPLIED_PATH)
    assert len(names(paths.DONE)) == 1


def test_clip_rejected_by_the_sweep_meanwhile_is_rejected(server, monkeypatch):
    sweep_first(monkeypatch)
    res = post(server, unknown_ats_clip())
    assert res.posting.outcome == "rejected"
    assert res.posting.reason.startswith("no company name")


def test_clip_the_sweep_crashed_on_meanwhile_is_error(server, monkeypatch):
    def broken_render(*args, **kwargs):
        raise ValueError("render bug")

    monkeypatch.setattr(pipeline, "render", broken_render)
    sweep_first(monkeypatch)
    res = post(server, lever_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "error"
    assert res.posting.reason.startswith("internal error:")
    assert res.posting.reason == "internal error: ValueError: render bug"


def test_failed_reason_file_is_error_not_rejected(server, monkeypatch):
    """The pipeline moved the clip to rejected/ but couldn't write its reason file: that's our
    own failure, not the sweep's work, so the answer stays `error`."""
    real = Path.write_text

    def no_reason_file(self, *args, **kwargs):
        if self.name.endswith(".reason.txt"):
            raise OSError("disk full")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", no_reason_file)
    res = post(server, unknown_ats_clip())
    assert res.status == "saved"
    assert res.posting.outcome == "error"
    assert res.posting.reason == "internal error: OSError: disk full"
    name = res.file.removeprefix("clips/inbox/")
    assert names(paths.REJECTED) == [name]


# ---- startup sweep ---------------------------------------------------------------------


@pytest.fixture
def running(scout_paths, monkeypatch):
    """Start `serve(0)` in a thread; yields a function that waits until `cond()` holds."""
    started = []

    class Recorded(Server):
        def __init__(self, port):
            super().__init__(port)
            started.append(self)

    monkeypatch.setattr(server_module, "Server", Recorded)
    log = logging.getLogger("scout.server")
    monkeypatch.setattr(log, "handlers", [])  # serve() adds a stderr handler; drop it afterwards
    level = log.level
    thread = threading.Thread(target=server_module.serve, args=(0,), daemon=True)

    def wait(cond, seconds=5.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if cond():
                return True
            time.sleep(0.05)
        return cond()

    yield thread, started, wait
    if started:
        started[0].shutdown()
    thread.join(timeout=5)
    log.setLevel(level)


def test_startup_sweep_parses_the_inbox(running, logs):
    thread, started, wait = running
    clips = []
    for i, name in enumerate(["ashby-applied", "pages/lever-builders"]):
        stored = load_fixture(name)
        path = paths.INBOX / f"20261201-12000{i}-{stored.key}.json"
        path.write_text(stored.model_dump_json(), encoding="utf-8")
        clips.append(path.name)

    thread.start()
    assert wait(lambda: names(paths.DONE) == sorted(clips)), names(paths.INBOX)
    assert names(paths.INBOX) == []
    assert wait(lambda: any(m == "startup sweep: 2 clips" for m in logs.messages))
    written = [m for m in logs.messages if m.startswith("posting written companies/")]
    assert len(written) == 2
    # Serving didn't wait for the sweep.
    port = started[0].server_address[1]
    status, _ = request((port, f"localhost:{port}"), "GET", "/health")
    assert status == 200


def test_startup_sweep_with_broken_parser_only_logs(running, logs, monkeypatch):
    thread, started, wait = running
    monkeypatch.setitem(sys.modules, "scout.pipeline", None)
    thread.start()
    assert wait(lambda: any(m == "startup sweep failed" for m in logs.messages))
    assert wait(lambda: bool(started))
    port = started[0].server_address[1]
    status, data = request((port, f"localhost:{port}"), "GET", "/health")
    assert status == 200
    assert Health.model_validate_json(data).ok is True
