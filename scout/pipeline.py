"""One clip from `clips/inbox/` to `<output>/<company>/<title>/job-description.md`.

`<output>` is `config.output_dir()`: the shared folder (`output.dir`), or
`companies/` by default. The consumer moves ready files out of it at any moment, so
nothing here assumes a file it saw a moment ago is still there; scout only prunes the empty
folders a move leaves behind.

This is the only place where the steps are chained: validate the stored clip, `extract`,
`check_on_page` (rule 6), `find_flags` and `render`, `check_output`, pick the
folder, write, move the clip. `scout parse` runs it over the inbox; the server calls
`process_clip` after every save; `scout retry` calls it on clips in `rejected/`
(`scout/retry.py`). A clip may come from any folder: it moves to the one its result asks for.

The clip's folder is its state: `inbox/` = not parsed yet, `done/` = parsed (a file exists for
its key), `rejected/` = parsed and refused (`<stem>.reason.txt` next to it says why).
"""

import fcntl
import json
import os
import sys
import threading
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from scout import config, paths
from scout.check import Source, check_on_page, check_output
from scout.config import Config, ConfigError, FilterConfig, ParseConfig
from scout.extract import ExtractError, extract
from scout.filter import filter_posting
from scout.flags import find_flags
from scout.posting import JobPosting
from scout.protocol import ClipOutcome, ParseSummary, PostingResult, StoredClip
from scout.render import description_markdown, flag_kinds, render
from scout.slug import SlugError, company_slug, title_slug

# Held for the whole of `process_clip` and `run_inbox`, so the server's request threads and its
# startup sweep never parse at the same time. Inside it, `_locked` also takes an exclusive
# `flock` on `clips/pipeline.lock`, so `scout parse` in a terminal and the server never write or
# prune in the output folder at the same time.
LOCK = threading.Lock()


@contextmanager
def _locked():
    """`LOCK`, then the file lock `paths.PIPELINE_LOCK` (creating `clips/` if missing)."""
    with LOCK:
        paths.PIPELINE_LOCK.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(paths.PIPELINE_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing the file releases the flock


class Reject(Exception):
    """The clip is refused; `reason` is the one line written to `<stem>.reason.txt`."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Filtered(Reject):
    """The posting parsed fine but isn't eligible (language or location; `scout/filter.py`).

    `record` is everything the filter found: it goes next to the clip in `clips/filtered/`.
    """

    def __init__(self, reason: str, record: dict[str, Any]):
        super().__init__(reason)
        self.record = record


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _rel(path: Path, base: Path) -> str:
    """`path` relative to the project root (`base`), with `/`; the full path if it lies outside."""
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return str(path)


def _clip_rel(path: Path) -> str:
    return _rel(path, paths.CLIPS.parent)


def _posting_rel(path: Path, out: Path) -> str:
    """Relative to the output folder's parent: `companies/…` by default, for example `job-postings/…` with `output.dir`."""
    return _rel(path, out.parent)


def _load(path: Path) -> StoredClip:
    raw = path.read_bytes()
    try:
        return StoredClip.model_validate_json(raw)
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise Reject(f"invalid clip: {where}: {first['msg']}" if where else f"invalid clip: {first['msg']}") from None


def _source(posting: JobPosting) -> Source:
    if posting.description_html is not None:
        return ("html", posting.description_html)
    return ("text", posting.description_text or "")


def existing_key(file: Path) -> str | None:
    """The `scout_key` in the front matter of a written `job-description.md`, or None."""
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        return None
    for line in lines[1:]:
        if line == "---":
            break
        if line.startswith("scout_key: "):
            try:
                value = json.loads(line[len("scout_key: "):])
            except ValueError:
                return None
            return value if isinstance(value, str) else None
    return None


def _target(posting: JobPosting, out: Path) -> tuple[Path, bool]:
    """(where the file goes, whether it is already written there).

    `<title-slug>` if free or holding this key; else `<title-slug>-<key[:6]>`, checked the same way.
    A file that vanishes while it is checked (the consumer took it) leaves its folder free.
    """
    try:
        folder = out / company_slug(posting.company)
        title = title_slug(posting.title)
    except SlugError as err:
        raise Reject(str(err)) from None
    names = [title, f"{title}-{posting.key[:6]}"]
    for name in names:
        file = folder / name / paths.OUTPUT_NAME
        try:
            if not file.exists():
                return file, False
            key = existing_key(file)
        except FileNotFoundError:
            return file, False
        if key == posting.key:
            return file, True
        if key is None and not file.exists():  # gone between the two checks
            return file, False
    raise Reject(
        f"no free folder: {_posting_rel(folder / names[0], out)} and {_posting_rel(folder / names[1], out)} "
        "both hold other postings"
    )


def _write(file: Path, text: str) -> None:
    """Write atomically (`.tmp` in the same folder, then `os.replace`). Never overwrites."""
    file.parent.mkdir(parents=True, exist_ok=True)
    if file.exists():
        raise FileExistsError(f"{file} already exists")
    tmp = file.with_name(file.name + ".tmp")
    try:
        with open(tmp, "wb") as out:
            out.write(text.encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, file)
    finally:
        tmp.unlink(missing_ok=True)


def _rmdir(folder: Path) -> None:
    """Remove `folder` if it is empty. Never raises: one that is gone or not empty stays as it is."""
    try:
        os.rmdir(folder)
    except OSError:
        pass


def _subfolders(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return []


def _prune(out: Path) -> None:
    """Remove empty `<company>/<title>/` folders, then empty `<company>/` folders, in `out`.

    Called under both locks. Never `out` itself, never a folder holding anything (a `.tmp`
    included: `rmdir` only removes empty folders). Never raises.
    """
    for company in _subfolders(out):
        for title in _subfolders(company):
            _rmdir(title)
        _rmdir(company)


def _move(clip: Path, folder: Path) -> Path:
    """Move the clip to `folder`. The notes about its old result (`.reason.txt`,
    `.decision.json`) don't move along: they are removed once the clip has left."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / clip.name
    os.replace(clip, dest)
    if dest != clip:
        for note in (".reason.txt", ".decision.json"):
            try:
                clip.with_name(clip.stem + note).unlink(missing_ok=True)
            except OSError:  # the clip has moved; a leftover note is no reason to fail
                pass
    return dest


def _delivered(key: str, clip: Path) -> bool:
    """Whether another clip of this posting is in `clips/done/`, so its file was written before."""
    return any(other != clip for other in paths.DONE.glob(f"*-{key}.json"))


def _reject(clip: Path, reason: str) -> Path:
    """Move the clip to `clips/rejected/` and write `<stem>.reason.txt` (one line) next to it."""
    dest = _move(clip, paths.REJECTED)
    (paths.REJECTED / f"{clip.stem}.reason.txt").write_text(reason + "\n", encoding="utf-8")
    return dest


def _internal(err: BaseException) -> str:
    traceback.print_exception(err, file=sys.stderr)
    return _one_line(f"internal error: {type(err).__name__}: {err}")


Settings = tuple[ParseConfig, Path, FilterConfig | None]


def _log_decision(record: dict[str, Any]) -> None:
    """Append one line to `clips/filter-log.jsonl`. Best effort: a full disk never loses a posting."""
    try:
        paths.FILTER_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(paths.FILTER_LOG, "a", encoding="utf-8") as log:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _prepare(
    path: Path, cfg: ParseConfig, out: Path, fcfg: FilterConfig | None = None, *, use_model: bool = True
) -> tuple[PostingResult, str | None, Path | None, dict[str, Any] | None]:
    """Steps 1-6: (result, text to write or None, target file or None, filter record or None).

    Raises `Reject`, or `Filtered` (a `Reject`) when the filter turns the posting down.
    """
    stored = _load(path)
    try:
        posting = extract(stored)
    except ExtractError as err:
        raise Reject(err.reason) from None
    problems = check_on_page(posting, stored.clip.page_text, stored.clip.page_title)
    if problems:
        raise Reject(problems[0])
    hits = find_flags(description_markdown(posting), cfg)
    text = render(posting, hits)
    problems = check_output(text, _source(posting))
    if problems:
        raise Reject(f"output check failed: {problems[0]}")
    file, already = _target(posting, out)
    # Written before but no file now: the consumer took it. Never deliver it twice.
    taken = not already and _delivered(posting.key, path)
    record = None
    if fcfg is not None and fcfg.enabled and not already and not taken:
        description = description_markdown(posting)
        outcome = filter_posting(
            posting, description, fcfg,
            suspicious=any(h.kind in ("guard", "hidden-characters") for h in hits),
            use_model=use_model,
        )
        record = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "scout_key": posting.key,
                  "site": posting.site, "clip": path.name, **outcome.record}
        if outcome.verdict == "reject":
            raise Filtered(outcome.reason or "filtered", record)
    result = PostingResult(
        outcome="already" if already or taken else "written",
        path=None if taken else _posting_rel(file, out),
        title=posting.title,
        company=posting.company,
        flags=flag_kinds(posting, hits),
    )
    return result, (None if already or taken else text), file, record


def _config_error(path: Path, err: ConfigError) -> ClipOutcome:
    """A broken `config.json` is not the clip's fault: it stays in the inbox, no reason file."""
    reason = _one_line(f"config error: {err.message}")
    return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=reason))


def _settings() -> Settings:
    """The word lists, the output folder and the filter rules, from one fresh read of `config.json`."""
    cfg: Config = config.load()
    return cfg.parse, config.output_dir(cfg), cfg.filter


def _filter_out(clip: Path, reason: str, record: dict[str, Any]) -> Path:
    """Move the clip to `clips/filtered/`, with `<stem>.reason.txt` and `<stem>.decision.json`."""
    dest = _move(clip, paths.FILTERED)
    (paths.FILTERED / f"{clip.stem}.reason.txt").write_text(reason + "\n", encoding="utf-8")
    (paths.FILTERED / f"{clip.stem}.decision.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _log_decision(record)
    return dest


def _process(path: Path, dry_run: bool, settings: Settings) -> ClipOutcome:
    path = Path(path)
    cfg, out, fcfg = settings
    try:
        try:
            result, text, file, record = _prepare(path, cfg, out, fcfg, use_model=not dry_run)
        except Filtered as err:
            reason = _one_line(err.reason)
            if not dry_run:
                try:
                    path = _filter_out(path, reason, err.record)
                except Exception as move_err:
                    return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=_internal(move_err)))
            return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="rejected", reason=reason))
        except Reject as err:
            reason = _one_line(err.reason)
            if dry_run:
                return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="rejected", reason=reason))
            try:
                dest = _reject(path, reason)
            except Exception as move_err:
                return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=_internal(move_err)))
            return ClipOutcome(clip=_clip_rel(dest), posting=PostingResult(outcome="rejected", reason=reason))
        if dry_run:
            return ClipOutcome(clip=_clip_rel(path), posting=result)
        if text is not None:
            _write(file, text)
            _prune(out)
            if record is not None:
                _log_decision(record)
    except Exception as err:
        reason = _internal(err)
        if dry_run:
            return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=reason))
        try:
            dest = _reject(path, reason)
        except Exception as move_err:
            _internal(move_err)
            dest = path
        return ClipOutcome(clip=_clip_rel(dest), posting=PostingResult(outcome="error", reason=reason))
    # Written or already written: the clip moves on. A crash before this point is safe: the
    # next run finds the same scout_key (`already`) and moves the clip then.
    try:
        dest = _move(path, paths.DONE)
    except Exception as err:
        return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=_internal(err)))
    return ClipOutcome(clip=_clip_rel(dest), posting=result)


def process_clip(path: Path, *, dry_run: bool = False) -> ClipOutcome:
    """One clip through every step. Never raises.

    `dry_run`: steps 1-5 only (validate, extract, render, check, pick the folder); writes and
    moves nothing, and the outcome says what a real run would do.
    A broken `config.json` gives `error` (`config error: <message>`) and leaves the clip in the inbox.
    Runs under `LOCK` and the file lock; after a write, empty folders in the output folder are pruned.
    """
    path = Path(path)
    try:
        with _locked():
            try:
                settings = _settings()
            except ConfigError as err:
                return _config_error(path, err)
            return _process(path, dry_run, settings)
    except Exception as err:  # the lock file couldn't be created or opened
        return ClipOutcome(clip=_clip_rel(path), posting=PostingResult(outcome="error", reason=_internal(err)))


def run_inbox(*, dry_run: bool = False) -> ParseSummary:
    """Every `*.json` in `clips/inbox/`, sorted by name (oldest first), through `process_clip`.

    `config.json` is loaded once up front. If it is broken, nothing is processed: every inbox
    clip is an `error` with `config error: <message>` and stays in the inbox.
    Runs under `LOCK` and the file lock, and starts by pruning empty folders in the output
    folder (not on a dry run, which changes nothing on disk).
    """
    with _locked():
        clips = sorted(c for c in paths.INBOX.glob("*.json") if c.is_file()) if paths.INBOX.is_dir() else []
        try:
            settings = _settings()
        except ConfigError as err:
            return ParseSummary(results=[_config_error(clip, err) for clip in clips])
        if not dry_run:
            _prune(settings[1])
        return ParseSummary(results=[_process(clip, dry_run, settings) for clip in clips])
