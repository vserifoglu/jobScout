"""Scout's local server: the search page, its progress store, and the add-on's clips.

Standard library HTTP plus the pydantic models of `scout.protocol`. Listens on 127.0.0.1
only, so only this machine can reach it. Run it with `scout serve [--port N]`.

Routes:
  GET /, /index.html, /searches.html -> searches.html
  GET /progress   -> progress.json
  PUT /progress   -> merge the browser's progress into progress.json, return the result
  POST /clip      -> save a v1 clip from the Firefox add-on to clips/inbox/, then parse it
                     (extension/PROTOCOL.md, "`posting`")
  GET /health     -> `Health`

The search page part (`/`, `/progress`) behaves exactly as `serve.py` did, plain-text
errors included. The clip and health routes answer JSON built from the protocol models.
Clip content is untrusted data: it is validated and stored, never interpreted.

The parser (`scout.pipeline`) is imported lazily, inside the `/clip` handler and the startup
sweep, never at the top of this file: if a parser module is broken, the search page, `/health`
and saving clips keep working, and `/clip` says so in `posting`.
"""

import importlib
import json
import logging
import os
import sys
import threading
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import BaseModel, ValidationError

from scout import paths, sites
from scout.protocol import (
    MAX_BODY_BYTES,
    PROTOCOL_VERSION,
    STORED_FORMAT,
    Clip,
    ClipError,
    ClipResult,
    Health,
    PostingResult,
    StoredClip,
    posting_key,
)

# One line per event, never page content (the URL is checked to hold no whitespace). `serve()`
# sends it to stderr, which the journal picks up.
log = logging.getLogger("scout.server")

# ---- search page store (unchanged from serve.py) -----------------------------

MAX_BODY = 2_000_000     # PUT /progress
KEEP_RUNS = 60           # per search
KEEP_REMOVED_DAYS = 120  # forget undo markers after this

progress_lock = threading.Lock()
clip_lock = threading.Lock()


def empty():
    return {"runs": {}, "removed": [], "cadence": 3, "cadenceAt": ""}


def read_data():
    try:
        return clean(json.loads(paths.PROGRESS.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return empty()


def write_data(data):
    tmp = paths.PROGRESS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, paths.PROGRESS)


def clean(d):
    """Keep only the fields the page uses, with the right types."""
    out = empty()
    if not isinstance(d, dict):
        return out
    runs = d.get("runs")
    if isinstance(runs, dict):
        for sid, lst in runs.items():
            if not isinstance(sid, str) or not isinstance(lst, list):
                continue
            good = [
                {"t": r["t"], "w": r.get("w") if r.get("w") in ("d", "w", "m") else "w"}
                for r in lst
                if isinstance(r, dict) and isinstance(r.get("t"), str) and len(r["t"]) <= 25
            ]
            if good:
                out["runs"][sid] = good
    removed = d.get("removed")
    if isinstance(removed, list):
        out["removed"] = [x for x in removed if isinstance(x, str)]
    if d.get("cadence") in (1, 2, 3, 7):
        out["cadence"] = d["cadence"]
    if isinstance(d.get("cadenceAt"), str):
        out["cadenceAt"] = d["cadenceAt"]
    return out


def merge(a, b):
    """Union of both sides' searches, minus anything either side removed."""
    cutoff = (datetime.now() - timedelta(days=KEEP_REMOVED_DAYS)).strftime("%Y-%m-%d")
    removed = {x for x in a["removed"] + b["removed"] if x.rsplit("@", 1)[-1][:10] >= cutoff}
    runs = {}
    for side in (a, b):
        for sid, lst in side["runs"].items():
            for r in lst:
                if f"{sid}@{r['t']}" in removed:
                    continue
                runs.setdefault(sid, {})[r["t"]] = r
    out = empty()
    out["runs"] = {sid: [v[t] for t in sorted(v)][-KEEP_RUNS:] for sid, v in sorted(runs.items())}
    out["removed"] = sorted(removed)
    newer = a if a["cadenceAt"] >= b["cadenceAt"] else b
    out["cadence"], out["cadenceAt"] = newer["cadence"], newer["cadenceAt"]
    return out


# ---- clips ---------------------------------------------------------------------


def clip_rel(path) -> str:
    """`clips/inbox/<name>.json`, the form the protocol answers with."""
    return path.relative_to(paths.CLIPS.parent).as_posix()


def already_saved(key: str) -> bool:
    for folder in (paths.INBOX, paths.DONE):
        if folder.is_dir() and any(folder.glob(f"*-{key}.json")):
            return True
    return False


def save_clip(clip: Clip):
    """Write the clip as a `StoredClip` to clips/inbox/ and return its path; None if the
    posting was saved before. The caller holds `clip_lock`."""
    key = posting_key(clip.url)
    if already_saved(key):
        return None
    now = datetime.now().astimezone()
    stored = StoredClip(format=STORED_FORMAT, key=key, received_at=now, clip=clip)
    paths.INBOX.mkdir(parents=True, exist_ok=True)
    path = paths.INBOX / f"{now.strftime('%Y%m%d-%H%M%S')}-{key}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(stored.model_dump_json(indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def validation_message(err: ValidationError, model: type[BaseModel]) -> str:
    """`<field>: <message>; …` for the first 3 errors. Input is never echoed: a `loc` part is
    shown only when it is a field name of `model` or a list index; any other part (an unknown
    key the request sent, a key inside a JSON-LD object) becomes `unknown field`."""
    known = set(model.model_fields)
    parts = []
    for e in err.errors()[:3]:
        names = [str(p) if isinstance(p, int) or p in known else "unknown field" for p in e["loc"]]
        where = ".".join(names) or "(top level)"
        parts.append(f"{where}: {e['msg']}")
    return "; ".join(parts)


def is_json_error(err: ValidationError) -> bool:
    return any(e["type"] == "json_invalid" for e in err.errors())


# ---- parse on save -----------------------------------------------------------


def _one_line(text: str) -> str:
    return " ".join(text.split())


def load_pipeline():
    """`scout.pipeline`, imported now (not when this module loads). Raises what the import raises."""
    return importlib.import_module("scout.pipeline")


def log_posting(clip: str, posting: PostingResult) -> None:
    """`posting <outcome> <path or clip> <reason>`: the path for written/already, else the clip."""
    where = posting.path if posting.outcome in ("written", "already") and posting.path else clip
    line = f"posting {posting.outcome} {where}" + (f" {posting.reason}" if posting.reason else "")
    (log.error if posting.outcome == "error" else log.info)(line)


def moved_away(path, pipeline) -> PostingResult | None:
    """If the startup sweep parsed this clip between its save and our parse, what became of it.

    The sweep and `/clip` both take the pipeline's lock, but a clip saved just before the sweep
    lists the inbox is parsed by the sweep, and our own call then finds no file. None (keep the
    pipeline's `error`) unless the clip is in `clips/done/`, or in `clips/rejected/` with its
    `<stem>.reason.txt`: a clip moved there whose reason file couldn't be written is our own
    failed reject, not the sweep's work.
    """
    done = paths.DONE / path.name
    if done.is_file():
        # Parsed and written: a dry run of the moved clip finds the written file ("already").
        return pipeline.process_clip(done, dry_run=True).posting
    for folder in (paths.REJECTED, paths.FILTERED):
        if not (folder / path.name).is_file():
            continue
        try:
            reason = _one_line((folder / f"{path.stem}.reason.txt").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return None
        if reason:
            # The sweep's parser crashed on it: the pipeline writes such reasons as "internal error: …".
            outcome = "error" if reason.startswith("internal error:") else "rejected"
            return PostingResult(outcome=outcome, reason=reason)
    return None


def parse_saved(path) -> PostingResult:
    """Run the pipeline on a clip just saved to the inbox. Never raises: the save stands."""
    clip = clip_rel(path)
    try:
        pipeline = load_pipeline()
    except Exception as err:
        log.exception("parser unavailable")
        posting = PostingResult(outcome="error", reason=_one_line(f"parser unavailable: {type(err).__name__}: {err}"))
        log_posting(clip, posting)
        return posting
    try:
        outcome = pipeline.process_clip(path)
        posting = outcome.posting
        # A crash inside the parser moves the clip to rejected/ (outcome.clip says so). A clip
        # that was gone before the parser could read it stays "in the inbox" in the outcome.
        if posting.outcome == "error" and outcome.clip == clip and not path.exists():
            posting = moved_away(path, pipeline) or posting
        clip = outcome.clip
    except Exception as err:
        log.exception("internal error while parsing %s", clip)
        posting = PostingResult(outcome="error", reason=_one_line(f"internal error: {type(err).__name__}: {err}"))
    log_posting(clip, posting)
    return posting


def startup_sweep() -> None:
    """Parse whatever is left in the inbox, once. Only logs; never raises."""
    try:
        summary = load_pipeline().run_inbox()
        log.info("startup sweep: %d clips", len(summary.results))
        for result in summary.results:
            log_posting(result.clip, result.posting)
    except Exception:
        log.exception("startup sweep failed")


# ---- HTTP ------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    server_version = "scout"

    # -- gatekeeping (PROTOCOL.md: allowed Host and Origin) --

    def allowed(self):
        """Search page routes: our Host, and no Origin or our own page's."""
        if self.headers.get("Host") not in self.server.hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in self.server.origins

    def refusal(self, header=None):
        """Why a protocol route (`/clip`, `/health`) is refused, or None if it's allowed.

        The add-on's origin is moz-extension://<random id per install>."""
        if self.headers.get("Host") not in self.server.hosts:
            return "Host not allowed"
        origin = self.headers.get("Origin")
        if not (origin is None or origin in self.server.origins or origin.startswith("moz-extension://")):
            return "Origin not allowed"
        if header is not None and self.headers.get("X-Scout") != header:
            return f"missing header X-Scout: {header}"
        return None

    # -- answers --

    def send(self, code, body, ctype):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_json(self, data):
        self.send(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def send_model(self, code, model: BaseModel):
        self.send(code, model.model_dump_json(), "application/json; charset=utf-8")

    def send_error_json(self, code, message):
        self.send_model(code, ClipError(error=message))

    # -- routes --

    def do_GET(self):
        if self.path == "/health":
            return self.guarded(self.health)
        if not self.allowed():
            return self.send(403, "Forbidden", "text/plain")
        if self.path in ("/", "/index.html", "/searches.html"):
            try:
                page = paths.SEARCH_PAGE.read_bytes()
            except FileNotFoundError:
                return self.send(404, "No searches.html yet: run make setup", "text/plain")
            return self.send(200, page, "text/html; charset=utf-8")
        if self.path == "/progress":
            with progress_lock:
                return self.send_json(read_data())
        self.send(404, "Not found", "text/plain")

    def do_PUT(self):
        if not self.allowed() or self.path != "/progress":
            return self.send(403, "Forbidden", "text/plain")
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self.send(413, "Too large", "text/plain")
        try:
            incoming = clean(json.loads(self.rfile.read(length)))
        except ValueError:
            return self.send(400, "Not JSON", "text/plain")
        with progress_lock:
            merged = merge(read_data(), incoming)
            write_data(merged)
        self.send_json(merged)

    def do_POST(self):
        # The custom header makes browsers ask permission first (CORS preflight), which this
        # server never grants (there is no do_OPTIONS), so web pages can't post here. The
        # add-on can, through its localhost permission.
        if self.path != "/clip":
            return self.send_error_json(403, "unknown path")
        self.guarded(self.clip)

    def guarded(self, route):
        """Run a protocol route; if the server itself fails, log the traceback to stderr
        (the journal) and answer 500 with a fixed message instead of dropping the line."""
        try:
            route()
        except Exception:
            traceback.print_exc()
            self.send_error_json(500, "server error; see the server's log")

    def clip(self):
        why = self.refusal(header="clip")
        if why:
            return self.send_error_json(403, why)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self.send_error_json(400, "bad Content-Length")
        if length < 0:
            return self.send_error_json(400, "bad Content-Length")
        if length > MAX_BODY_BYTES:
            return self.send_error_json(413, f"body too large (limit {MAX_BODY_BYTES} bytes)")
        body = self.rfile.read(length) if length else b""
        try:
            clip = Clip.model_validate_json(body)
        except ValidationError as e:
            if is_json_error(e):
                return self.send_error_json(400, f"not JSON: {validation_message(e, Clip)}")
            return self.send_error_json(422, validation_message(e, Clip))
        if not sites.on_list(clip.url):
            return self.send_model(200, ClipResult(status="not-listed"))
        with clip_lock:
            path = save_clip(clip)
        if path is None:
            return self.send_model(200, ClipResult(status="duplicate"))
        # The save is durable now and the lock is released; parsing can't undo it.
        file = clip_rel(path)
        log.info("saved %s %s", file, clip.url)
        self.send_model(200, ClipResult(status="saved", file=file, posting=parse_saved(path)))

    def health(self):
        why = self.refusal()
        if why:
            return self.send_error_json(403, why)
        inbox = sum(1 for _ in paths.INBOX.glob("*.json")) if paths.INBOX.is_dir() else 0
        self.send_model(200, Health(ok=True, protocol=PROTOCOL_VERSION, inbox=inbox))

    def log_message(self, fmt, *args):
        pass  # keep the journal quiet


class Server(ThreadingHTTPServer):
    """Binds 127.0.0.1 only. The allowed Host and Origin values come from the port it
    actually listens on, so a test on a free port or a try-out on 8766 behaves like 8765."""

    def __init__(self, port: int):
        super().__init__(("127.0.0.1", port), Handler)
        real = self.server_address[1]
        self.hosts = {f"localhost:{real}", f"127.0.0.1:{real}"}
        self.origins = {f"http://{h}" for h in self.hosts}


def setup_logging() -> None:
    """INFO and up from `scout.server` to stderr, one line each (the journal adds the time)."""
    if not log.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def serve(port: int | None = None) -> None:
    """Run the server until interrupted; port defaults to `paths.PORT` (8765).

    Once the socket listens, a daemon thread parses what is left in the inbox (the startup
    sweep); serving never waits for it.
    """
    setup_logging()
    server = Server(paths.PORT if port is None else port)  # bound and listening
    threading.Thread(target=startup_sweep, name="startup-sweep", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
