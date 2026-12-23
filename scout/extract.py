"""Build a `JobPosting` from a stored clip: the core's side of the source plugins (`scout/sources/`).

`extract` picks the plugin for the page's host, takes its `Draft` and turns it into a checked
`JobPosting`. It knows no site, and no plugin is trusted: a crash or a description that isn't the
clip's own text refuses this one clip, with a reason that names the plugin. Writes no files, uses no clock.
"""

import html

from pydantic import ValidationError

from scout import sources
from scout.posting import JobPosting
from scout.protocol import Clip, StoredClip
from scout.sources import Draft, SourceError
from scout.sources.base import host_of, one_line


class ExtractError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _read(clip: Clip) -> tuple[str, Draft]:
    """(plugin name, its draft). Whatever goes wrong inside the plugin becomes an `ExtractError`."""
    plugin = sources.pick(clip.url)
    name = sources.name(plugin)
    try:
        return name, plugin.read(clip)
    except SourceError as err:
        raise ExtractError(f"{name}: {err.reason}") from None
    except Exception as err:  # a plugin's bug costs its own clip only; the message could quote the page
        raise ExtractError(f"the {name} plugin failed: {type(err).__name__}") from err


def _is_verbatim(draft: Draft, clip: Clip) -> bool:
    """True if the description is the clip's own: part of the page text, or a job data value."""
    if draft.description_text is not None and draft.description_text not in clip.page_text:
        return False
    if draft.description_html is not None:
        values = [v for posting in clip.job_postings for v in posting.values() if isinstance(v, str)]
        return any(draft.description_html in (v, html.unescape(v)) for v in values)
    return True


def extract(stored: StoredClip) -> JobPosting:
    """Turn a stored clip into a `JobPosting`, or raise `ExtractError` with a readable reason."""
    clip = stored.clip
    name, draft = _read(clip)
    company = one_line(draft.company)
    if company is None:
        raise ExtractError("no company name: no job data on the page and the URL doesn't name one")
    if not _is_verbatim(draft, clip):
        raise ExtractError(f"the {name} plugin changed the description")
    flags: list[str] = []
    if draft.company_from_url:
        flags.append("company-from-url")
    if draft.description_text is not None:
        flags.append("description-from-page-text")
    try:
        return JobPosting(
            key=stored.key,
            title=one_line(draft.title) or "",
            company=company,
            description_html=draft.description_html,
            description_text=draft.description_text,
            description_source="page-text" if draft.description_html is None else "job-posting-data",
            url=clip.url,
            site=host_of(clip.url),
            posting_id=draft.posting_id,
            date_posted=draft.date_posted,
            valid_through=draft.valid_through,
            employment_types=draft.employment_types,
            workplace=draft.workplace,
            locations=draft.locations,
            salary=draft.salary,
            saved_at=stored.received_at,
            extract_flags=flags,
        )
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "posting"
        raise ExtractError(f"invalid posting: {where}: {first['msg']}") from None
