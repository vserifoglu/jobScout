"""Folder names for a posting: lowercase ASCII words joined by dashes, at most 80 characters.

Clash handling (`-<key[:6]>`) needs the disk, so it lives in the pipeline.
"""

import re
import unicodedata
from pathlib import Path

from scout.posting import JobPosting

MAX_SLUG = 80
UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
# Letters that NFKD doesn't split into an ASCII letter and an accent (applied after lowercasing).
LETTERS = str.maketrans({"ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})
LEGAL_FORMS = [
    "GmbH", "mbH", "AG", "SE", "KG", "KGaA", "UG", "OHG", "e.V.", "gGmbH", "& Co.", "Inc", "Inc.",
    "LLC", "Ltd", "Ltd.", "Limited", "B.V.", "N.V.", "S.A.", "S.L.", "S.r.l.", "Oy", "AB", "ApS", "plc",
]
# Whole words only: no letter, digit or underscore right before or after. Longest first, so
# `Inc.` wins over `Inc` and `KGaA` over `KG`.
LEGAL_FORM = re.compile(
    "|".join(rf"(?<!\w){re.escape(form)}(?!\w)" for form in sorted(LEGAL_FORMS, key=len, reverse=True)),
    re.IGNORECASE,
)


class SlugError(ValueError):
    """The name has no letter or digit left to make a folder name from."""


def _separators(text: str) -> str:
    """Every character that isn't a letter or digit (`L*`, `N*`) becomes a space.

    Combining marks (`M*`) stay: they are the accents NFKD drops next (such as the dot that
    `"İ".lower()` leaves after the `i`), not separators.
    """
    return "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)


def slugify(text: str) -> str:
    """Lowercase ASCII, umlauts and a few letters transliterated, symbols are separators,
    other accents removed, runs of anything else → `-`, ≤ 80 chars."""
    text = unicodedata.normalize("NFC", text).lower().translate(UMLAUTS).translate(LETTERS)
    text = _separators(text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:MAX_SLUG].rstrip("-")


def _must(slug: str, what: str, name: str) -> str:
    if not slug:
        raise SlugError(f"no letters or digits in the {what} {name!r} to make a folder name")
    return slug


def company_slug(name: str) -> str:
    """`Nordwind Technologies Düsseldorf GmbH` → `nordwind-technologies-duesseldorf`.

    Legal forms are dropped first; a name that is nothing but a legal form keeps it.
    """
    return _must(slugify(LEGAL_FORM.sub(" ", name)) or slugify(name), "company", name)


def title_slug(title: str) -> str:
    """`Senior/Staff Engineer (m/w/d)` → `senior-staff-engineer-m-w-d`."""
    return _must(slugify(title), "title", title)


def output_dir(posting: JobPosting) -> Path:
    """`companies/<company-slug>/<title-slug>`, relative to the project root."""
    return Path("companies") / company_slug(posting.company) / title_slug(posting.title)
