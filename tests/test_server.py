"""`scout/server.py`: POST /clip and GET /health on protocol v1, and `scout migrate-clips`.

The server runs in a thread on a free port (never 8765) with every path in tmp_path
(`scout_paths`). Clip text here is hand-made; fixture text is untrusted data.
"""

import http.client
import json
import shutil
import threading

import pytest
from pydantic import ValidationError

from conftest import FIXTURES, load_fixture
from scout import cli, paths, sites
from scout.protocol import MAX_BODY_BYTES, Clip, ClipError, ClipResult, Health, StoredClip, posting_key
from scout.server import Server

LEVER = "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666"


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


def request(server, method, path, body=None, headers=None):
    """One HTTP request; returns (status, headers, body bytes)."""
    port, host = server
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    sent = {"Host": host}
    sent.update(headers or {})
    try:
        conn.request(method, path, body=body, headers=sent)
        resp = conn.getresponse()
        return resp.status, resp.headers, resp.read()
    finally:
        conn.close()


CLIP_HEADERS = {"Content-Type": "application/json", "X-Scout": "clip"}


def clip(**changes) -> dict:
    d = {
        "protocol": 1,
        "url": LEVER,
        "page_title": "Engineer - Acme",
        "referrer": "https://www.google.com/",
        "trigger": "auto",
        "captured_at": "2026-12-02T09:30:00.123Z",
        "job_postings": [{"@type": "JobPosting", "title": "Engineer", "hiringOrganization": {"name": "Acme"}}],
        "page_text": "Engineer at Acme. Ünïcödé text stays as it is.\n" * 10,
    }
    d.update(changes)
    return d


def post(server, body, headers=CLIP_HEADERS):
    """POST /clip; returns (status, model). The body always validates as ClipResult or ClipError."""
    raw = body if isinstance(body, (bytes, str)) else json.dumps(body)
    status, resp_headers, data = request(server, "POST", "/clip", raw, headers)
    assert resp_headers["Content-Type"] == "application/json; charset=utf-8"
    assert resp_headers["Cache-Control"] == "no-store"
    if status == 200:
        return status, ClipResult.model_validate_json(data)
    return status, ClipError.model_validate_json(data)


def inbox_files():
    return sorted(paths.INBOX.glob("*"))


# ---- POST /clip ----------------------------------------------------------------


def test_saved_then_duplicate(server):
    sent = clip()
    status, res = post(server, sent)
    assert status == 200
    assert res.status == "saved"
    assert res.posting.outcome == "written"  # parsed on save: the clip moved on to done/
    assert inbox_files() == []
    files = sorted(paths.DONE.glob("*"))
    assert len(files) == 1
    assert res.file == f"clips/inbox/{files[0].name}"
    assert files[0].name.endswith("-" + StoredClip.model_validate_json(files[0].read_bytes()).key + ".json")

    status, res = post(server, clip(url=LEVER + "?utm_source=x", trigger="button"))
    assert (status, res.status, res.file, res.posting) == (200, "duplicate", None, None)
    assert inbox_files() == []
    assert sorted(paths.DONE.glob("*")) == files


def test_duplicate_found_in_inbox(server):
    # A clip not parsed yet (e.g. saved while the parser was down) waits in clips/inbox/.
    stored = StoredClip.model_validate_json(json.dumps({
        "format": 1, "key": posting_key(LEVER), "received_at": "2026-12-02T09:30:01+01:00", "clip": clip(),
    }))
    waiting = paths.INBOX / f"20261202-093001-{stored.key}.json"
    waiting.write_text(stored.model_dump_json(), encoding="utf-8")
    before = waiting.read_bytes()

    status, res = post(server, clip(url=LEVER + "?utm_source=x", trigger="button"))
    assert (status, res.status, res.file, res.posting) == (200, "duplicate", None, None)
    assert inbox_files() == [waiting]
    assert waiting.read_bytes() == before
    assert list(paths.DONE.iterdir()) == []


def test_saved_file_is_stored_clip(server):
    sent = clip()
    _, res = post(server, sent)
    # Parsed on save: the file moved, unchanged, from clips/inbox/ to clips/done/.
    stored = StoredClip.model_validate_json((paths.DONE / res.file.removeprefix("clips/inbox/")).read_bytes())
    assert stored.format == 1
    assert stored.key == posting_key(LEVER)
    assert stored.received_at.tzinfo is not None
    assert stored.clip == Clip.model_validate_json(json.dumps(sent))
    assert stored.clip.page_text == sent["page_text"]
    assert stored.clip.job_postings == sent["job_postings"]
    stamp = stored.received_at.strftime("%Y%m%d-%H%M%S")
    assert res.file == f"clips/inbox/{stamp}-{stored.key}.json"
    assert not list(paths.INBOX.glob("*.tmp"))


def test_duplicate_found_in_done(server):
    _, res = post(server, clip())
    assert (paths.DONE / res.file.removeprefix("clips/inbox/")).is_file()  # parsed on save
    status, res = post(server, clip(url=LEVER + "/apply"))
    assert (status, res.status) == (200, "duplicate")
    assert inbox_files() == []


def test_v0_body_is_422(server):
    v0 = {
        "url": LEVER,
        "title": "Engineer",
        "referrer": "",
        "manual": False,
        "jobPosting": [],
        "text": "Engineer",
    }
    status, res = post(server, v0)
    assert status == 422
    assert res.error.count(";") == 2  # the first 3 errors
    assert "protocol" in res.error
    assert inbox_files() == []


def test_one_bad_field_is_named(server):
    status, res = post(server, clip(captured_at="2026-12-02T09:30:00"))  # no time zone
    assert status == 422
    assert res.error.startswith("captured_at: ")
    status, res = post(server, clip(trigger="manual"))
    assert status == 422
    assert res.error.startswith("trigger: ")


def test_not_json_is_400(server):
    status, res = post(server, b"{nope")
    assert status == 400
    assert inbox_files() == []


def test_missing_header_is_403(server):
    status, res = post(server, clip(), headers={"Content-Type": "application/json"})
    assert status == 403
    assert "X-Scout" in res.error
    assert inbox_files() == []


def test_evil_origin_is_403(server):
    status, _ = post(server, clip(), headers={**CLIP_HEADERS, "Origin": "https://evil.example"})
    assert status == 403
    assert inbox_files() == []


def test_foreign_host_is_403(server):
    status, _ = post(server, clip(), headers={**CLIP_HEADERS, "Host": "localhost:8765"})
    assert status == 403  # the server listens on another port, so 8765 isn't its host
    assert inbox_files() == []


def test_addon_origin_is_allowed(server):
    port, _ = server
    for origin in ("moz-extension://0d1e2f3a-aaaa-bbbb-cccc-1234567890ab", f"http://127.0.0.1:{port}"):
        status, res = post(server, clip(url=f"{LEVER}?o={len(origin)}"), headers={**CLIP_HEADERS, "Origin": origin})
        assert (status, res.status) == (200, "saved")


@pytest.mark.parametrize("path", ["/clips", "/sites"])
def test_wrong_path_is_403(server, path):
    status, headers, data = request(server, "POST", path, json.dumps(clip()), CLIP_HEADERS)
    assert status == 403
    ClipError.model_validate_json(data)
    assert inbox_files() == []


@pytest.mark.parametrize("url", ["https://www.youtube.com/", "https://www.linkedin.com/jobs/view/1"])
def test_unlisted_or_banned_is_not_listed(server, url):
    status, res = post(server, clip(url=url))
    assert (status, res.status, res.file, res.posting) == (200, "not-listed", None, None)
    assert inbox_files() == []


def test_clip_saved_after_the_site_is_added_to_the_list(server):
    sent = clip(url="https://careers.acme.com/jobs/1")
    status, res = post(server, sent)
    assert (status, res.status) == (200, "not-listed")

    with paths.SITES.open("a", encoding="utf-8") as f:
        f.write("\ncareers.acme.com\n")

    status, res = post(server, sent)
    assert (status, res.status) == (200, "saved")  # the list is read fresh


def test_body_over_limit_is_413(server):
    port, host = server
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("POST", "/clip", skip_host=True)
        conn.putheader("Host", host)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("X-Scout", "clip")
        conn.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
        conn.endheaders()
        resp = conn.getresponse()  # the server answers before reading any of the body
        status, data = resp.status, resp.read()
    finally:
        conn.close()
    assert status == 413
    assert str(MAX_BODY_BYTES + 1) not in ClipError.model_validate_json(data).error
    assert inbox_files() == []


def test_huge_extra_key_is_not_echoed(server):
    key = "K" * 1_000_000
    status, res = post(server, {**clip(), key: 1})
    assert status == 422
    assert res.error == "unknown field: Extra inputs are not permitted"
    assert "KKK" not in res.error


def test_script_key_is_not_echoed(server):
    status, res = post(server, {**clip(), "<script>alert(1)</script>": 1})
    assert status == 422
    assert "<script>" not in res.error
    assert res.error.startswith("unknown field: ")
    # A key inside a JSON-LD object isn't echoed either; list indexes and field names are.
    status, res = post(server, clip(job_postings=[{"<b>": 1}, 5]))
    assert status == 422
    assert res.error.startswith("job_postings.1: ")
    assert "<b>" not in res.error


def test_server_failure_is_500_with_fixed_message(server, monkeypatch, capsys):
    from scout import server as server_module

    def boom(*args, **kwargs):
        raise RuntimeError("secret detail /home/x")

    monkeypatch.setattr(server_module, "save_clip", boom)
    status, res = post(server, clip())
    assert status == 500
    assert "secret detail" not in res.error

    assert "secret detail" in capsys.readouterr().err  # logged for the journal instead


def test_page_text_over_limit_is_422(server):
    status, res = post(server, clip(page_text="x" * 1_500_001))
    assert status == 422
    assert res.error.startswith("page_text: ")


# ---- GET /health ----------------------------------------------------------------


def test_health(server):
    status, headers, data = request(server, "GET", "/health")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    health = Health.model_validate_json(data)
    assert health == Health(ok=True, protocol=1, inbox=0)

    (paths.INBOX / f"20261202-093000-{posting_key(LEVER)}.json").write_text("{}", encoding="utf-8")  # not parsed yet
    (paths.INBOX / "ignored.json.tmp").write_text("{}", encoding="utf-8")
    _, _, data = request(server, "GET", "/health", headers={"Origin": "moz-extension://abc"})
    assert Health.model_validate_json(data).inbox == 1


def test_health_foreign_host_is_403(server):
    status, _, data = request(server, "GET", "/health", headers={"Host": "evil.example"})
    assert status == 403
    ClipError.model_validate_json(data)
    status, _, data = request(server, "GET", "/health", headers={"Origin": "https://evil.example"})
    assert status == 403


def test_server_binds_loopback_only(scout_paths):
    srv = Server(0)
    try:
        assert srv.server_address[0] == "127.0.0.1"
        port = srv.server_address[1]
        assert srv.hosts == {f"localhost:{port}", f"127.0.0.1:{port}"}
    finally:
        srv.server_close()


# ---- scout migrate-clips ----------------------------------------------------------


def test_migrate_ashby_applied(scout_paths, capsys):
    src = paths.INBOX / "20261201-224135-43a689dbc9cf47fa.json"
    shutil.copyfile(FIXTURES / "ashby-applied-v0.json", src)
    with pytest.raises(ValidationError):
        StoredClip.model_validate_json(src.read_bytes())

    assert cli.main(["migrate-clips"]) == 0
    files = sorted(paths.INBOX.iterdir())
    assert [f.name for f in files] == ["20261201-224135-43a689dbc9cf47fa.json"]
    stored = StoredClip.model_validate_json(files[0].read_bytes())
    assert stored == load_fixture("ashby-applied")
    assert capsys.readouterr().out == "migrated: clips/inbox/20261201-224135-43a689dbc9cf47fa.json\n"

    before = files[0].read_bytes()
    assert cli.main(["migrate-clips"]) == 0
    assert capsys.readouterr().out == "skipped: clips/inbox/20261201-224135-43a689dbc9cf47fa.json (already v1)\n"
    assert files[0].read_bytes() == before


def test_migrate_renames_when_key_changes(scout_paths, capsys):
    shutil.copyfile(FIXTURES / "ashby-applied-v0.json", paths.DONE / "20261201-224135-0000000000000000.json")
    assert cli.main(["migrate-clips"]) == 0
    assert [f.name for f in paths.DONE.iterdir()] == ["20261201-224135-43a689dbc9cf47fa.json"]
    assert capsys.readouterr().out == (
        "migrated: clips/done/20261201-224135-0000000000000000.json"
        " -> clips/done/20261201-224135-43a689dbc9cf47fa.json\n"
    )


def test_migrate_reports_bad_files(scout_paths, capsys):
    bad = paths.INBOX / "20261201-000000-1111111111111111.json"
    bad.write_text('{"title": "no url"}', encoding="utf-8")
    shutil.copyfile(FIXTURES / "ashby-applied-v0.json", paths.INBOX / "20261201-224135-43a689dbc9cf47fa.json")
    assert cli.main(["migrate-clips"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("failed: clips/inbox/20261201-000000-1111111111111111.json: ")
    assert out[1] == "migrated: clips/inbox/20261201-224135-43a689dbc9cf47fa.json"
    assert bad.read_text(encoding="utf-8") == '{"title": "no url"}'
