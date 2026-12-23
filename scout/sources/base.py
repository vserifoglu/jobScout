"""The contract between the core and its source plugins.

A plugin is one module in `scout/sources/` that knows one page format. It has two functions:

    def handles(host: str) -> bool     # is this page mine? `host` is lowercase
    def read(clip: Clip) -> Draft      # what the page says

It only reads the clip it is given. Everything else (checks, flags, filter, files) is the core's.
The helpers below are what several plugins need; a rule for a single format stays in its plugin.
"""

import re
from collections.abc import Iterable
from datetime import date
from typing import Literal, Protocol
from urllib.parse import urlparse

from scout.posting import Location, Salary
from scout.protocol import Clip, Strict


class SourceError(Exception):
    """The plugin can't read this page. `reason` is shown to the user and logged: never page text."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Draft(Strict):
    """What a plugin read from one clip. Leave out what the page doesn't say; never guess.

    Exactly one description: `description_html` copied from the page's job data, or
    `description_text` copied from `page_text`. The core refuses any other wording.
    """

    title: str | None = None
    company: str | None = None
    company_from_url: bool = False  # the name comes from the URL or its host, not from the page
    description_html: str | None = None
    description_text: str | None = None
    posting_id: str | None = None
    date_posted: date | None = None
    valid_through: date | None = None
    employment_types: list[str] = []
    workplace: Literal["remote", "not stated"] = "not stated"
    locations: list[Location] = []
    salary: Salary | None = None


class Plugin(Protocol):
    __name__: str

    def handles(self, host: str) -> bool: ...

    def read(self, clip: Clip) -> Draft: ...


def host_of(url: str) -> str:
    """The lowercase host, or "" for a URL without a readable one."""
    try:
        return urlparse(url).hostname or ""
    except ValueError:
        return ""


def on_host(host: str, sites: Iterable[str]) -> bool:
    """True if `host` is one of `sites` or a subdomain of one."""
    return any(host == site or host.endswith("." + site) for site in sites)


def first_label(url: str) -> str | None:
    """`https://acme.teamtailor.com/jobs/1` -> `acme`."""
    return host_of(url).split(".")[0] or None


def path_segments(url: str) -> list[str]:
    """`https://jobs.lever.co/acme/123` -> `["acme", "123"]`."""
    return [part for part in urlparse(url).path.split("/") if part]


def one_line(value: str | None) -> str | None:
    """Every run of whitespace (line breaks included) becomes one space; None if nothing is left."""
    if value is None:
        return None
    return " ".join(value.split()) or None


def page_lines(clip: Clip) -> list[str]:
    """The page's non-empty lines, each through `one_line`."""
    return [line for raw in clip.page_text.splitlines() if (line := one_line(raw))]


# What separates the job title from the rest of a tab title: "Dev - Berlin", "Dev | Careers".
_SEPARATOR = re.compile(r"\s[-–—|]\s")


def heading(lines: list[str], tab: str) -> int | None:
    """Index of the job title on the page: the longest line the tab title starts with.

    The tab must end there or go on with a separator, so "Dev" isn't found in "Developer - Acme".
    """
    found = [
        i for i, line in enumerate(lines)
        if tab.startswith(line) and (tab == line or _SEPARATOR.match(tab, len(line)))
    ]
    return max(found, key=lambda i: (len(lines[i]), -i), default=None)


def with_url_company(draft: Draft, name: str | None) -> Draft:
    """`draft` with `name` as its company, marked as such, if the page's job data named none."""
    name = one_line(name)
    if draft.company is not None or name is None:
        return draft
    return draft.model_copy(update={"company": name, "company_from_url": True})
