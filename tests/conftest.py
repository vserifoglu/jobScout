"""Shared test helpers.

- `scout_paths`: points every folder and file in `scout.paths` into `tmp_path`, so no test
  ever touches the real clips/, companies/, progress.json or searches.html.
- `load_fixture(name)`: reads `tests/fixtures/<name>-v0.json` (untrusted job-page data)
  and converts it to a v1 `StoredClip`.
- `load_clip(name)`: reads `tests/fixtures/<name>.json`, a clip already in v1.
"""

import json
import os
import shutil
from pathlib import Path

import pytest

# Before `scout.paths` is imported: tests never read the personal data folder of whoever runs them.
os.environ.pop("SCOUT_HOME", None)

from scout import config, migrate, paths
from scout.protocol import StoredClip

TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures"

# The tests' own site list: the hosts of the made-up pages. The example list may change freely.
JOB_SITES = """# sites
jobs.lever.co
jobs.ashbyhq.com
job-boards.greenhouse.io
myworkdayjobs.com
join.com
jobs.personio.de
xing.com/jobs
de.indeed.com
stellenanzeigen.de
arbeitnow.com
swissdevjobs.ch
wellfound.com
solactive.com
"""


def load_fixture(name: str) -> StoredClip:
    """`load_fixture("ashby-applied")` or `load_fixture("pages/ashby-review")`."""
    return migrate.from_v0((FIXTURES / f"{name}-v0.json").read_bytes())


def example_config() -> config.Config:
    """The example config (`examples/config.json`), the one a new install starts with. Tests that
    need the word lists read it here, never the user's config.json."""
    return config.Config.model_validate_json((paths.EXAMPLES / "config.json").read_bytes())


def load_clip(name: str) -> StoredClip:
    """`load_clip("sources/indeed")`: a made-up v1 clip, in the form stored in `clips/`."""
    return StoredClip.model_validate_json((FIXTURES / f"{name}.json").read_bytes())


@pytest.fixture
def scout_paths(tmp_path, monkeypatch):
    """Point every path in `scout.paths` into `tmp_path` and return `tmp_path`.

    `ROOT` and `DATA` are `tmp_path` too, so a relative `output.dir` lands in it. The config copy drops any
    `output` and `filter` sections the example config.json has, so postings go to `tmp_path/companies`
    (`paths.COMPANIES`), and `HOME` points at `tmp_path/home`: a test that sets `~/…` itself
    still never reaches the real home or the real shared folder.

    Creates clips/inbox, clips/done, clips/rejected, the empty clips/pipeline.lock, companies/ (output)
    and sites/, site lists for the tests, a copy of the example config.json (`examples/`), and a copy of extension/
    (manifest, schemas).
    searches.html is a one-line stand-in (scout comes without a search page); progress.json is not created.
    """
    real = {name: getattr(paths, name) for name in ("EXTENSION",)}
    examples = paths.EXAMPLES  # the settings of a new install, never anyone's personal files

    clips = tmp_path / "clips"
    companies = tmp_path / "companies"
    extension = tmp_path / "extension"
    new = {
        "ROOT": tmp_path,
        "DATA": tmp_path,
        "CLIPS": clips,
        "INBOX": clips / "inbox",
        "DONE": clips / "done",
        "REJECTED": clips / "rejected",
        "FILTERED": clips / "filtered",
        "FILTER_LOG": clips / "filter-log.jsonl",
        "PIPELINE_LOCK": clips / "pipeline.lock",
        "COMPANIES": companies,
        "SITES": tmp_path / "sites" / "job-sites.txt",
        "BANNED": tmp_path / "sites" / "banned-sites.txt",
        "COMPANY_SITES": tmp_path / "sites" / "company-sites.txt",
        "CONFIG": tmp_path / "config.json",
        "SEARCH_PAGE": tmp_path / "searches.html",
        "PROGRESS": tmp_path / "progress.json",
        "EXTENSION": extension,
        "MANIFEST": extension / "manifest.json",
        "PROTOCOL_SCHEMAS": extension / "protocol",
        "DIST": tmp_path / "dist",
    }
    for folder in ("INBOX", "DONE", "REJECTED", "COMPANIES"):
        new[folder].mkdir(parents=True, exist_ok=True)
    new["PIPELINE_LOCK"].touch()  # as after the first parse, so a dry run's listing stays the same
    (tmp_path / "sites").mkdir()
    new["SITES"].write_text(JOB_SITES, encoding="utf-8")
    new["BANNED"].write_text("# banned\nlinkedin.com\n", encoding="utf-8")
    shutil.copyfile(examples / "sites" / "company-sites.txt", new["COMPANY_SITES"])
    settings = json.loads((examples / "config.json").read_text(encoding="utf-8"))
    settings.pop("output", None)  # never the real shared folder
    settings.pop("server", None)  # never the port of a server that is really running
    settings.pop("filter", None)  # never the real model; tests that need a filter add their own
    new["CONFIG"].write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    new["SEARCH_PAGE"].write_text("<!doctype html><title>searches</title>\n", encoding="utf-8")
    shutil.copytree(real["EXTENSION"], extension)

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    for name, value in new.items():
        monkeypatch.setattr(paths, name, value)
    return tmp_path
