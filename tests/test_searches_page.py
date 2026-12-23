"""Safety net for the search page: `searches.html` and its `/progress` store.

These tests pin down what the first server, `serve.py`, answered. They talk HTTP only; only
the `search_server` fixture knows which server runs. The expected values were copied from what `serve.py` actually answered.
"""

import http.client
import importlib.util
import json
import shutil
import threading
import urllib.parse
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

import pytest

from scout import paths


@pytest.fixture
def search_server(scout_paths):
    """`scout.server` in a thread on a free port, with every path in `scout.paths` in tmp_path.

    Yields `(base_url, host_header)`. Never binds port 8765. The tests find the page copy
    and the progress file at `tmp_path / "searches.html"` and `tmp_path / "progress.json"`
    (`scout_paths` puts a small page there and leaves the progress file absent).
    """
    from scout.server import Server

    assert paths.SEARCH_PAGE == scout_paths / "searches.html"
    assert paths.PROGRESS == scout_paths / "progress.json"

    server = Server(0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", f"localhost:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def request(server, method, path, body=None, headers=None):
    """One HTTP request; returns (status, headers, body bytes)."""
    base_url, host_header = server
    u = urllib.parse.urlsplit(base_url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    sent = {"Host": host_header}
    sent.update(headers or {})
    try:
        conn.request(method, path, body=body, headers=sent)
        resp = conn.getresponse()
        return resp.status, resp.headers, resp.read()
    finally:
        conn.close()


EMPTY = {"runs": {}, "removed": [], "cadence": 3, "cadenceAt": ""}


def yesterday():
    # Undo markers older than 120 days are forgotten, so the test dates must be recent.
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")


@pytest.mark.parametrize("path", ["/", "/index.html", "/searches.html"])
def test_get_page(search_server, tmp_path, path):
    status, headers, body = request(search_server, "GET", path)
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    assert body == (tmp_path / "searches.html").read_bytes()


def test_get_progress_without_file(search_server, tmp_path):
    status, headers, body = request(search_server, "GET", "/progress")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    assert json.loads(body) == EMPTY
    assert not (tmp_path / "progress.json").exists()


def test_put_progress_merges_and_cleans(search_server, tmp_path):
    day = yesterday()
    sent = {
        "runs": {
            "s1": [{"t": f"{day}T09:00", "w": "d"}],
            "s2": [{"t": f"{day}T10:00", "w": "x"}, {"t": "bad" * 10}, 5],
        },
        "removed": [],
        "cadence": 7,
        "cadenceAt": f"{day}T08:00",
        "extra": 1,
    }
    status, headers, body = request(
        search_server, "PUT", "/progress", json.dumps(sent), {"Content-Type": "application/json"}
    )
    expected = {
        "runs": {
            "s1": [{"t": f"{day}T09:00", "w": "d"}],
            "s2": [{"t": f"{day}T10:00", "w": "w"}],
        },
        "removed": [],
        "cadence": 7,
        "cadenceAt": f"{day}T08:00",
    }
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert json.loads(body) == expected
    assert json.loads((tmp_path / "progress.json").read_text(encoding="utf-8")) == expected

    # The same server answers it back on GET.
    status, _, body = request(search_server, "GET", "/progress")
    assert status == 200
    assert json.loads(body) == expected

    # A removed marker from the page drops that run; the newer cadence is kept.
    sent2 = {"runs": {}, "removed": [f"s1@{day}T09:00"], "cadence": 3, "cadenceAt": ""}
    status, _, body = request(
        search_server, "PUT", "/progress", json.dumps(sent2), {"Content-Type": "application/json"}
    )
    expected2 = {
        "runs": {"s2": [{"t": f"{day}T10:00", "w": "w"}]},
        "removed": [f"s1@{day}T09:00"],
        "cadence": 7,
        "cadenceAt": f"{day}T08:00",
    }
    assert status == 200
    assert json.loads(body) == expected2
    assert json.loads((tmp_path / "progress.json").read_text(encoding="utf-8")) == expected2


def test_put_progress_bad_json(search_server, tmp_path):
    status, headers, body = request(
        search_server, "PUT", "/progress", "{nope", {"Content-Type": "application/json"}
    )
    assert status == 400
    assert body == b"Not JSON"
    assert not (tmp_path / "progress.json").exists()


def test_put_progress_empty_body(search_server, tmp_path):
    status, _, body = request(search_server, "PUT", "/progress", b"")
    assert status == 413
    assert body == b"Too large"
    assert not (tmp_path / "progress.json").exists()


def test_foreign_host_is_refused(search_server):
    status, _, body = request(search_server, "GET", "/", headers={"Host": "evil.example"})
    assert status == 403
    assert body == b"Forbidden"


def test_foreign_origin_is_refused(search_server):
    status, _, body = request(
        search_server, "GET", "/progress", headers={"Origin": "https://evil.example"}
    )
    assert status == 403
    assert body == b"Forbidden"


def test_unknown_path(search_server):
    status, headers, body = request(search_server, "GET", "/nope")
    assert status == 404
    assert body == b"Not found"
    assert headers["Cache-Control"] == "no-store"


def test_missing_page_says_what_to_do(search_server):
    paths.SEARCH_PAGE.unlink()
    status, _, body = request(search_server, "GET", "/")
    assert status == 404 and b"make setup" in body
