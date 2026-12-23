"""Indeed: no job data. The page text has the job title on one line and the employer on the next,
and the tab title is `<title> - <place> - Indeed.com`.

Lines before the title vary (menu, "Diese Stellenanzeige ist auf Indeed abgelaufen"), so the
title line is found through the tab title, not by its position.
"""

import re

from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, SourceError, heading, on_host, one_line, page_lines

HOSTS = ("indeed.com",)
TAB_END = re.compile(r"\s[-|]\sIndeed(\.com)?$", re.IGNORECASE)


def handles(host: str) -> bool:
    return on_host(host, HOSTS)


def _is_place(line: str, place: str) -> bool:
    """True for the place from the tab title, alone or (with a postal code) at the end of an address."""
    return line == place or (place[:1].isdigit() and line.endswith(place))


def read(clip: Clip) -> Draft:
    draft = standard.read(clip)
    if draft.company is not None:
        return draft
    lines = page_lines(clip)
    tab = TAB_END.sub("", one_line(clip.page_title) or "")
    at = heading(lines, tab)
    if at is None or at + 1 == len(lines):
        raise SourceError("can't find the job title on the page (a search page, or a new layout)")
    title, company = lines[at], lines[at + 1]
    if _is_place(company, tab[len(title):].strip(" -–—|")):
        raise SourceError("the page names no employer")
    return draft.model_copy(update={"title": title, "company": company})
