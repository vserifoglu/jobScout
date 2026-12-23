"""A company's own career site, listed with its name in `sites/company-sites.txt`.

Every job on such a site is that company's, so the list fills in a company the job data doesn't
name. Never list a job board: its jobs are other companies'. Without a title in the job data, the
tab title is cut to the job title when the page shows that as a line (`Dev - Job Detail | Nimbulon`).
"""

from scout import sites
from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, heading, host_of, one_line, page_lines, with_url_company


def handles(host: str) -> bool:
    return sites.company_name(host) is not None


def read(clip: Clip) -> Draft:
    draft = standard.read(clip)
    tab = one_line(clip.page_title)
    if tab is not None and draft.title == tab:
        lines = page_lines(clip)
        at = heading(lines, tab)
        if at is not None:
            draft = draft.model_copy(update={"title": lines[at]})
    return with_url_company(draft, sites.company_name(host_of(clip.url)))
