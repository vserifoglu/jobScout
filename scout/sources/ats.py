"""Hiring platforms that host many companies and name the company in the URL.

Normal job data; the URL only fills in a company the job data doesn't name.
"""

from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, first_label, host_of, path_segments, with_url_company

# The first path segment names the company: jobs.lever.co/<company>/…
FIRST_PATH = {
    "jobs.ashbyhq.com", "jobs.lever.co", "jobs.eu.lever.co", "jobs.smartrecruiters.com",
    "apply.workable.com",
}
# The first subdomain label names the company: <company>.teamtailor.com
SUBDOMAIN_SUFFIXES = (
    ".jobs.personio.de", ".jobs.personio.com", ".teamtailor.com", ".recruitee.com",
    ".breezy.hr", ".softgarden.io",
)
JOIN = "join.com"  # join.com/companies/<company>/…


def handles(host: str) -> bool:
    return host in FIRST_PATH or host == JOIN or host.endswith(SUBDOMAIN_SUFFIXES)


def _company(url: str) -> str | None:
    host, segments = host_of(url), path_segments(url)
    if host in FIRST_PATH:
        return segments[0] if segments else None
    if host == JOIN:
        return segments[1] if len(segments) >= 2 and segments[0] == "companies" else None
    return first_label(url)


def read(clip: Clip) -> Draft:
    return with_url_company(standard.read(clip), _company(clip.url))
