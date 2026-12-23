"""`scout retry`: rejected clips through the pipeline again, after a fix.

A clip is parsed where it lies, in `clips/rejected/`, by the same `pipeline.process_clip` as a
new one: it moves on if it passes, and stays with a fresh reason if it doesn't. The lock is
taken per clip, so the server gets its turn between two of them. It runs in this process, not
in the server: the pipeline's file lock keeps the two apart.

One posting can have several rejected clips (clicked again after a reject). They are kept
together, newest first, so `last 3` means three postings. The functions that choose
(`everything`, `last`, `named`) all return the same shape; `scout/cli.py` maps each child
command to one of them.
"""

from pathlib import Path, PurePosixPath

from scout import paths, pipeline
from scout.protocol import ClipOutcome, ParseSummary

GAP = "   "

Posting = list[Path]  # the rejected clips of one posting, newest first


class UnknownClip(Exception):
    """No rejected clip has this name."""


def everything() -> list[Posting]:
    """Every rejected posting, newest first. File names are `<date>-<time>-<key>.json`."""
    clips = sorted((c for c in paths.REJECTED.glob("*.json") if c.is_file()), key=lambda c: c.name, reverse=True)
    postings: dict[str, Posting] = {}
    for clip in clips:
        postings.setdefault(clip.stem.rsplit("-", 1)[-1], []).append(clip)
    return list(postings.values())


def last(count: int) -> list[Posting]:
    """The `count` newest rejected postings."""
    return everything()[:count]


def named(name: str) -> list[Posting]:
    """The one clip called `name`. Only compared with the names in the folder, never used as a path."""
    for posting in everything():
        for clip in posting:
            if name in (clip.name, clip.stem):
                return [[clip]]
    raise UnknownClip(f"no rejected clip is called {name!r} (scout retry list shows the names)")


def run(postings: list[Posting]) -> ParseSummary:
    """Retry every clip. A posting's older clips find it `already` written and move on too."""
    return ParseSummary(results=[pipeline.process_clip(clip) for posting in postings for clip in posting])


def preview(postings: list[Posting]) -> list[ClipOutcome]:
    """What a retry would do now, one outcome per posting: its first clip that passes, else its newest."""
    outcomes = []
    for posting in postings:
        tried = []
        for clip in posting:
            tried.append(pipeline.process_clip(clip, dry_run=True))
            if tried[-1].posting.outcome in ("written", "already"):
                break
        passed = tried[-1].posting.outcome in ("written", "already")
        outcomes.append(tried[-1] if passed else tried[0])
    return outcomes


def print_preview(outcomes: list[ClipOutcome]) -> int:
    """Print one line per posting, with the clip's name for `scout retry clip`; exit code as `scout parse`."""
    for outcome in outcomes:
        p = outcome.posting
        if p.outcome == "written":
            word, detail = "passes", PurePosixPath(p.path).parent.as_posix()
        elif p.outcome == "already":
            word, detail = "already", "delivered before"
        else:
            word, detail = p.outcome, p.reason
        print(f"{word:<10}{PurePosixPath(outcome.clip).name}{GAP}{detail}")
    passing = sum(o.posting.outcome == "written" for o in outcomes)
    print("---")
    print(f"{passing} of {len(outcomes)} rejected postings would pass now; nothing was changed")
    print("the model part of the filter only runs on a real retry, so it may still drop some")
    return 1 if any(o.posting.outcome == "error" for o in outcomes) else 0
