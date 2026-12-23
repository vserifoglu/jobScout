"""The default: a page with normal schema.org job data (`JobPosting` JSON-LD).

What the job data leaves out comes from the page itself: the title from the tab title, the
description from the page text. Other plugins start from `read` and add what their format needs.
"""

import html
import re
from datetime import date
from typing import Any

from scout.posting import Location, Salary
from scout.protocol import Clip
from scout.sources.base import Draft, one_line

EMPLOYMENT = {
    "FULL_TIME": "Full time",
    "PART_TIME": "Part time",
    "CONTRACTOR": "Contractor",
    "TEMPORARY": "Temporary",
    "INTERN": "Intern",
    "VOLUNTEER": "Volunteer",
    "PER_DIEM": "Per diem",
    "OTHER": "Other",
}


def _str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _label(value: Any) -> str | None:
    """A title or company on one line, HTML entities decoded once (`&amp;` → `&`), as the page shows it."""
    text = _str(value)
    return None if text is None else one_line(html.unescape(text))


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _date(value: Any) -> date | None:
    if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _company(posting: dict) -> str | None:
    org = posting.get("hiringOrganization")
    return _label(org.get("name") if isinstance(org, dict) else org)


def _posting_id(posting: dict) -> str | None:
    ident = posting.get("identifier")
    if isinstance(ident, dict):
        ident = ident.get("value")
    if isinstance(ident, bool):
        return None
    if isinstance(ident, (int, float)):
        return str(ident)
    return _str(ident)


def _description(posting: dict) -> str | None:
    text = posting.get("description")
    if not isinstance(text, str) or not text.strip():
        return None
    if "<" not in text and "&lt;" in text:
        text = html.unescape(text)
    return text


def _employment(posting: dict) -> list[str]:
    out: list[str] = []
    for item in _as_list(posting.get("employmentType")):
        item = _str(item)
        if item:
            mapped = EMPLOYMENT.get(item, item)
            if mapped not in out:
                out.append(mapped)
    return out


def _workplace(posting: dict) -> str:
    kinds = _as_list(posting.get("jobLocationType"))
    remote = any(isinstance(k, str) and "TELECOMMUTE" in k.upper() for k in kinds)
    return "remote" if remote else "not stated"


def _locations(posting: dict) -> list[Location]:
    out: list[Location] = []
    for place in _as_list(posting.get("jobLocation")):
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, str):
            loc = Location(city=_str(address))
        elif isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            loc = Location(
                city=_str(address.get("addressLocality")),
                region=_str(address.get("addressRegion")),
                postal_code=_str(address.get("postalCode")),
                country=_str(country),
            )
        else:
            continue
        if any((loc.city, loc.region, loc.postal_code, loc.country)) and loc not in out:
            out.append(loc)
    return out


def _salary(posting: dict) -> Salary | None:
    base = posting.get("baseSalary")
    if _num(base) is not None:
        return Salary(min=_num(base))
    if not isinstance(base, dict):
        return None
    value = base.get("value")
    currency = _str(base.get("currency"))
    if _num(value) is not None:
        return Salary(currency=currency, min=_num(value))
    if isinstance(value, dict):
        low, high = _num(value.get("minValue")), _num(value.get("maxValue"))
        if low is None and high is None:
            low = _num(value.get("value"))
        if low is None and high is None:
            return None
        return Salary(currency=currency, min=low, max=high, unit=_str(value.get("unitText")))
    return None


def handles(host: str) -> bool:
    return True


def read(clip: Clip) -> Draft:
    posting = clip.job_postings[0] if clip.job_postings else {}
    description = _description(posting)
    return Draft(
        title=_label(posting.get("title")) or one_line(clip.page_title),
        company=_company(posting),
        description_html=description,
        description_text=clip.page_text if description is None else None,
        posting_id=_posting_id(posting),
        date_posted=_date(posting.get("datePosted")),
        valid_through=_date(posting.get("validThrough")),
        employment_types=_employment(posting),
        workplace=_workplace(posting),
        locations=_locations(posting),
        salary=_salary(posting),
    )
