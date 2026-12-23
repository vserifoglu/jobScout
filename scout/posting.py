"""The parsed job posting: what `extract` builds from a stored clip.

The remaining flags come from `flags.py`, and `render.py` writes the Markdown file.
"""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, StringConstraints, model_validator

from scout.protocol import Strict, Url

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

MIN_DESCRIPTION_CHARS = 200

Flag = Literal[
    "guard",
    "hidden-characters",
    "asks-for-german",
    "german-description",
    "company-from-url",
    "description-from-page-text",
]


class Location(Strict):
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None


class Salary(Strict):
    currency: str | None = None
    min: float | None = None
    max: float | None = None
    unit: str | None = None


def visible_length(text: str) -> int:
    """Characters left once HTML tags are removed and whitespace is trimmed."""
    return len(re.sub(r"<[^>]*>", "", text).strip())


class JobPosting(Strict):
    key: str
    title: NonEmpty
    company: NonEmpty
    description_html: str | None
    description_text: str | None
    description_source: Literal["job-posting-data", "page-text"]
    url: Url
    site: NonEmpty
    posting_id: str | None
    date_posted: date | None
    valid_through: date | None
    employment_types: list[str]
    workplace: Literal["remote", "not stated"]
    locations: list[Location]
    salary: Salary | None
    saved_at: AwareDatetime
    extract_flags: list[Flag]

    @model_validator(mode="after")
    def _one_description(self):
        if (self.description_html is None) == (self.description_text is None):
            raise ValueError("exactly one of description_html and description_text must be set")
        text = self.description_html if self.description_html is not None else self.description_text
        if visible_length(text) < MIN_DESCRIPTION_CHARS:
            raise ValueError(f"description is shorter than {MIN_DESCRIPTION_CHARS} characters")
        return self
