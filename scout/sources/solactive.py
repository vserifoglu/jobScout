"""Solactive's career site: no job data, and every tab is called "Vacancy".

The page text has the title, the employment type, the city and "Share this job" on four lines.
"""

from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, SourceError, on_host, page_lines, with_url_company

HOSTS = ("solactive.com",)
END = "Share this job"
EMPLOYMENT = {"full-time", "part-time", "internship", "working student", "temporary"}


def handles(host: str) -> bool:
    return on_host(host, HOSTS)


def read(clip: Clip) -> Draft:
    lines = page_lines(clip)
    end = lines.index(END) if END in lines else 0
    if end < 3 or lines[end - 2].casefold() not in EMPLOYMENT:
        raise SourceError("can't find the job title on the page (not a vacancy, or a new layout)")
    draft = standard.read(clip).model_copy(update={"title": lines[end - 3]})
    return with_url_company(draft, "Solactive")
