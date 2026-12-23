"""Greenhouse boards: often no job data, a tab title of `Job Application for <title> at <company>`,
and the company as the first path segment."""

import re

from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, one_line, path_segments, with_url_company

HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"}
TAB = re.compile(r"^Job Application for (.+) at (.+)$", re.IGNORECASE)


def handles(host: str) -> bool:
    return host in HOSTS


def read(clip: Clip) -> Draft:
    draft = standard.read(clip)
    tab = one_line(clip.page_title)
    # Only a title that came from the tab is cut; one from the job data stays as it is.
    if tab is not None and draft.title == tab and (match := TAB.match(tab)):
        draft = draft.model_copy(update={"title": match.group(1).strip()})
    return with_url_company(draft, next(iter(path_segments(clip.url)), None))
