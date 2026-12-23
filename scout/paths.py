"""Every path scout uses, in one place.

Other modules read these as `paths.X` at call time (never `from scout.paths import X`),
so tests can point them into a temporary folder with monkeypatch.

`DATA` holds what is personal (config, site lists, search page, clips, progress, postings): the folder in
`SCOUT_HOME`, or the scout folder when that is unset or empty. Code stays under `ROOT`.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Example settings (config.json, sites/*.txt): `make setup` copies the missing ones into DATA.
EXAMPLES = ROOT / "examples"


def _data_folder(value: str | None) -> Path:
    """`SCOUT_HOME` with `~` expanded; a relative value ends the program with one line."""
    if not value:
        return ROOT
    try:
        folder = Path(value).expanduser()
    except RuntimeError:  # `~` with no home folder to expand it to: stays relative
        folder = Path(value)
    if not folder.is_absolute():
        raise SystemExit(f"scout: SCOUT_HOME must be an absolute path or start with ~, not {value!r}")
    return folder


DATA = _data_folder(os.environ.get("SCOUT_HOME"))

CLIPS = DATA / "clips"
INBOX = CLIPS / "inbox"
DONE = CLIPS / "done"
REJECTED = CLIPS / "rejected"
FILTERED = CLIPS / "filtered"  # parsed fine, but filtered out: wrong location or German level
FILTER_LOG = CLIPS / "filter-log.jsonl"  # one line per filter decision (review, later training)
PIPELINE_LOCK = CLIPS / "pipeline.lock"  # flock: one parser at a time, across processes

# The default output folder, used when `config.json` has no `output` section.
# The pipeline writes into `config.output_dir()`, never into this directly.
COMPANIES = DATA / "companies"
SITES = DATA / "sites" / "job-sites.txt"
BANNED = DATA / "sites" / "banned-sites.txt"
COMPANY_SITES = DATA / "sites" / "company-sites.txt"

CONFIG = DATA / "config.json"
SEARCH_PAGE = DATA / "searches.html"
PROGRESS = DATA / "progress.json"

EXTENSION = ROOT / "extension"
MANIFEST = EXTENSION / "manifest.json"
PROTOCOL_SCHEMAS = EXTENSION / "protocol"

DIST = ROOT / "dist"

OUTPUT_NAME = "job-description.md"
PORT = 8765
