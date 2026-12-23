"""Render a `JobPosting` into the text of `job-description.md`. Pure: no files, no clock.

The layout is a contract with whoever reads the files: a change is a new `SCOUT_FORMAT`. The description
is the JobPosting HTML converted by `htmlmd`, or the page text as it came; either way its
words are never changed.
"""

import json

from scout.flags import FlagHit
from scout.htmlmd import html_to_markdown
from scout.posting import JobPosting, Location, Salary

SCOUT_FORMAT = 1

# The kinds of flags, in the order they are written.
FLAG_ORDER = [
    "guard",
    "hidden-characters",
    "asks-for-german",
    "german-description",
    "company-from-url",
    "description-from-page-text",
]
FIXED_LINES = {
    "german-description": "- Description is in German",
    "company-from-url": "- Company name taken from the URL, not from the posting",
    "description-from-page-text": (
        "- Description is the whole page text (no job data on the page); may include menus and cookie text"
    ),
}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def description_markdown(posting: JobPosting) -> str:
    """The description exactly as it is written to the file, so the flags check this same text.

    Only the file's text form is enforced (`\\n` line ends, no trailing whitespace, no blank lines
    at either end); the words stay as they are.
    """
    if posting.description_html is not None:
        text = html_to_markdown(posting.description_html)
    else:
        text = posting.description_text
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def format_location(loc: Location) -> str:
    """`<postal code> <city>, <region>, <country>`, leaving out empty parts."""
    first = " ".join(part for part in (loc.postal_code, loc.city) if part)
    return ", ".join(part for part in (first, loc.region, loc.country) if part)


def format_number(value: float) -> str:
    """Comma thousands separators, no decimals unless the number has them."""
    return f"{int(value):,}" if value.is_integer() else f"{value:,}"


def format_salary(salary: Salary | None) -> str | None:
    """`<CURRENCY> <min>–<max> per <unit>`; one number if there is only one; `None` if none."""
    if salary is None:
        return None
    numbers = [n for n in (salary.min, salary.max) if n is not None]
    if not numbers:
        return None
    if len(numbers) == 2 and numbers[0] == numbers[1]:
        numbers = numbers[:1]
    text = "–".join(format_number(n) for n in numbers)
    if salary.currency:
        text = f"{salary.currency} {text}"
    if salary.unit:
        text = f"{text} per {salary.unit.lower()}"
    return text


def flag_kinds(posting: JobPosting, hits: list[FlagHit]) -> list[str]:
    """The front matter's `flags`: the kinds in table order, without duplicates."""
    present = set(posting.extract_flags) | {hit.kind for hit in hits}
    return [kind for kind in FLAG_ORDER if kind in present]


def _flag_lines(kinds: list[str], hits: list[FlagHit]) -> list[str]:
    lines: list[str] = []
    for kind in kinds:
        mine = [hit for hit in hits if hit.kind == kind]
        if kind == "guard":
            lines += [f"- ⚠ Guard: instruction-like text found: “{hit.excerpt}”" for hit in mine[:5]]
        elif kind == "hidden-characters":
            count = sum(hit.count or 0 for hit in mine)
            lines.append(f"- ⚠ Hidden characters: {count} zero-width or text-direction characters in the description")
        elif kind == "asks-for-german":
            lines += [f"- Asks for German: “{hit.excerpt}”" for hit in mine[:1]]
        else:
            lines.append(FIXED_LINES[kind])
    return lines


def render(posting: JobPosting, hits: list[FlagHit]) -> str:
    """The whole `job-description.md`: front matter, title, Scout flags, description."""
    kinds = flag_kinds(posting, hits)
    locations: list[str] = []
    for loc in posting.locations:
        text = format_location(loc)
        if text and text not in locations:
            locations.append(text)
    front = [
        ("scout_format", str(SCOUT_FORMAT)),
        ("title", _json(posting.title)),
        ("company", _json(posting.company)),
        ("locations", _json(locations)),
        ("workplace", _json(posting.workplace)),
        ("employment_type", _json(posting.employment_types)),
        ("salary", _json(format_salary(posting.salary))),
        ("date_posted", _json(posting.date_posted.isoformat() if posting.date_posted else None)),
        ("valid_through", _json(posting.valid_through.isoformat() if posting.valid_through else None)),
        ("posting_id", _json(posting.posting_id)),
        ("url", _json(posting.url)),
        ("site", _json(posting.site)),
        ("saved_at", _json(posting.saved_at.isoformat())),
        ("description_source", _json(posting.description_source)),
        ("flags", _json(kinds)),
        ("scout_key", _json(posting.key)),
    ]
    flags_block = "\n".join(_flag_lines(kinds, hits)) or "None."
    return (
        "---\n"
        + "".join(f"{key}: {value}\n" for key, value in front)
        + "---\n"
        + f"\n# {posting.title} at {posting.company}\n"
        + f"\n## Scout flags\n\n{flags_block}\n"
        + f"\n## Description\n\n{description_markdown(posting)}\n"
    )
