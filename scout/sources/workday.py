"""Workday: normal job data, but the company can carry an internal code: `922E Nimbulon Aerospace GmbH`."""

import re

from scout.protocol import Clip
from scout.sources import standard
from scout.sources.base import Draft, first_label, with_url_company


def handles(host: str) -> bool:
    return host.endswith(".myworkdayjobs.com")


def _without_code(company: str, page: str) -> str:
    """Drop a first word with a digit in it, but only if the page never shows it (`3M` stays)."""
    code, _, name = company.partition(" ")
    if not name or not any(c.isdigit() for c in code):
        return company
    shown = re.search(rf"(?<!\w){re.escape(code)}(?!\w)", page, re.IGNORECASE)
    return company if shown else name


def read(clip: Clip) -> Draft:
    draft = standard.read(clip)
    if draft.company is not None:
        company = _without_code(draft.company, f"{clip.page_title} {clip.page_text}")
        draft = draft.model_copy(update={"company": company})
    return with_url_company(draft, first_label(clip.url))
