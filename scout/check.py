"""Output check: does a `job-description.md` have the right layout, and the source's words?

Written on its own, not from the renderer, so that it can catch the renderer's mistakes. It only reports.
Rules 1-5 are `check_output`; rule 6 (title and company on the page) is `check_on_page`.
"""

import json
import re
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any, Literal

from scout.htmlmd import BLOCKS, HEADINGS
from scout.posting import JobPosting

Source = tuple[Literal["html", "text"], str]

KEYS = [
    "scout_format", "title", "company", "locations", "workplace", "employment_type", "salary",
    "date_posted", "valid_through", "posting_id", "url", "site", "saved_at", "description_source",
    "flags", "scout_key",
]  # fmt: skip
STRINGS = {"title", "company", "workplace", "url", "site", "saved_at", "description_source", "scout_key"}
OPTIONAL = {"salary", "date_posted", "valid_through", "posting_id"}
LISTS = {"locations", "employment_type", "flags"}
DROPPED = {"script", "style", "template", "noscript"}
FLAGS = {"guard", "hidden-characters", "asks-for-german", "german-description", "company-from-url", "description-from-page-text"}
MIN_DESCRIPTION_CHARS = 200
MAX_LINE_PROBLEMS = 50
WORKPLACE = ("remote", "not stated")
SOURCES = ("job-posting-data", "page-text")
WORD = re.compile(r"\w*[^\W\d_]\w*")
LINK_TARGET = re.compile(r"\]\([^)]*\)")
DESCRIPTION = "\n\n## Description\n\n"
# Tags that end a word, as in a browser (the tags htmlmd gives a line or block of their own).
BREAKS = BLOCKS | set(HEADINGS) | {"ul", "ol", "li", "tr", "td", "th", "br", "hr"}


def _parse(text: str) -> tuple[dict[str, Any] | None, list[str], int]:
    """(values, problems, offset of the body). `values` is None if the block is malformed."""
    if not text.startswith("---\n"):
        return None, ['the file does not start with "---"'], 0
    close = text.find("\n---\n", 3)
    if close < 0:
        return None, ['front matter is not closed by a "---" line'], 0
    lines = text[4:close].split("\n") if close > 3 else []
    pairs = [line.partition(": ") for line in lines]
    got = [p[0] for p in pairs]
    problems = [f'front matter line {i + 2} is not "key: value"' for i, p in enumerate(pairs) if not p[1]]
    problems += [f'front matter key "{k}" is missing' for k in KEYS if k not in got]
    problems += [f'front matter has unexpected key "{k}"' for k in dict.fromkeys(got) if k not in KEYS]
    problems += [f'front matter key "{k}" appears twice' for k in dict.fromkeys(got) if got.count(k) > 1]
    if not problems and got != KEYS:
        i = next(i for i, k in enumerate(got) if k != KEYS[i])
        problems.append(f'front matter keys are out of order: line {i + 2} has "{got[i]}", expected "{KEYS[i]}"')
    values: dict[str, Any] = {}
    if not problems:
        for key, _, raw in pairs:
            try:
                values[key] = json.loads(raw)
            except Exception:
                problems.append(f'front matter value of "{key}" is not valid JSON')
    return (None if problems else values), problems, close + 5


def read_front_matter(text: str) -> dict[str, Any] | None:
    """The 16 front-matter values decoded with `json.loads`, or None if the block is malformed."""
    return _parse(text)[0]


def _is_date(value: Any) -> bool:
    try:
        return isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None and bool(date.fromisoformat(value))
    except ValueError:
        return False


def _is_datetime_with_zone(value: Any) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _check_values(v: dict[str, Any]) -> list[str]:
    out = []
    for key in KEYS:
        x = v[key]
        if key == "scout_format":
            ok = type(x) is int
        elif key in STRINGS:
            ok = isinstance(x, str)
        elif key in OPTIONAL:
            ok = x is None or isinstance(x, str)
        else:
            ok = isinstance(x, list) and all(isinstance(i, str) for i in x)
        if not ok:
            kind = "an integer" if key == "scout_format" else "a list of strings" if key in LISTS else "a string"
            out.append(f'"{key}" must be {kind}{" or null" if key in OPTIONAL else ""}')
    if out:
        return out
    if v["scout_format"] != 1:
        out.append(f'"scout_format" must be 1, found {v["scout_format"]}')
    out += [f'"{k}" is empty' for k in ("title", "company") if not v[k].strip()]
    if v["workplace"] not in WORKPLACE:
        out.append(f'"workplace" must be one of {", ".join(WORKPLACE)}, found "{v["workplace"]}"')
    if v["description_source"] not in SOURCES:
        out.append(f'"description_source" must be one of {", ".join(SOURCES)}, found "{v["description_source"]}"')
    out += [f'"{k}" is not a YYYY-MM-DD date: "{v[k]}"' for k in ("date_posted", "valid_through") if v[k] is not None and not _is_date(v[k])]
    if not _is_datetime_with_zone(v["saved_at"]):
        out.append(f'"saved_at" is not an ISO 8601 time with a zone: "{v["saved_at"]}"')
    if not re.fullmatch(r"[0-9a-f]{16}", v["scout_key"]):
        out.append(f'"scout_key" is not 16 lowercase hex characters: "{v["scout_key"]}"')
    out += [f'"flags" has an unknown kind: "{f}"' for f in v["flags"] if f not in FLAGS]
    return out


def _check_body(text: str, v: dict[str, Any], start: int) -> tuple[list[str], str]:
    """Rule 3 problems and the description (without the final newline)."""
    head = f"\n# {v['title']} at {v['company']}\n\n## Scout flags\n\n"
    if not text.startswith(head, start):
        return [f'after the front matter, expected "# {v["title"]} at {v["company"]}" and "## Scout flags"'], ""
    rest = text[start + len(head) :]
    end = rest.find(DESCRIPTION)
    if end < 0:
        return ['the "## Description" section is missing'], ""
    flags_block, description = rest[:end], rest[end + len(DESCRIPTION) :]
    out = []
    if not v["flags"]:
        if flags_block != "None.":
            out.append(f'the flags section must be exactly "None." when "flags" is empty, found "{flags_block[:60]}"')
    elif flags_block == "None." or any(not line.startswith("- ") for line in flags_block.split("\n")):
        out.append('every line of the flags section must start with "- " when "flags" is not empty')
    return out, description.removesuffix("\n")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in DROPPED
        self.handle_data(" " if tag in BREAKS else "")

    def handle_endtag(self, tag):
        if tag in DROPPED:
            self.skip = max(self.skip - 1, 0)
        self.handle_data(" " if tag in BREAKS else "")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def source_words(source: Source) -> list[str]:
    kind, content = source
    if kind == "text":
        return WORD.findall(content)
    parser = _Text()
    parser.feed(content)
    parser.close()
    return WORD.findall("".join(parser.parts))


def markdown_words(description_md: str) -> list[str]:
    return WORD.findall(LINK_TARGET.sub("", description_md))


def _check_verbatim(description: str, source: Source) -> list[str]:
    expected, found = source_words(source), markdown_words(description)
    if expected == found:
        return []
    n = next((i for i, (a, b) in enumerate(zip(expected, found)) if a != b), min(len(expected), len(found)))
    a = expected[n] if n < len(expected) else ""
    b = found[n] if n < len(found) else ""
    return [f'description differs from the source at word {n + 1}: "{a}" vs "{b}"']


def _check(text: str, source: Source | None) -> list[str]:
    out = []
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        out.append("the text is not valid UTF-8")
    if "\r" in text:
        out.append("the file contains a carriage return (\\r)")
    bad = [i for i, line in enumerate(text.split("\n"), 1) if line.rstrip("\r") != line.rstrip()]
    out += [f"line {i} has trailing spaces" for i in bad[:MAX_LINE_PROBLEMS]]
    if len(bad) > MAX_LINE_PROBLEMS:
        out.append(f"and {len(bad) - MAX_LINE_PROBLEMS} more lines have trailing spaces")
    if not text.endswith("\n") or text.endswith("\n\n"):
        out.append("the file must end with exactly one newline")
    values, problems, start = _parse(text)
    out += problems
    if values is None:
        return out
    problems = _check_values(values)
    out += problems
    if problems:
        return out
    problems, description = _check_body(text, values, start)
    out += problems
    if problems:
        return out
    if len(description) < MIN_DESCRIPTION_CHARS:
        out.append(f"the description has {len(description)} characters, at least {MIN_DESCRIPTION_CHARS} are needed")
    if source is not None:
        out += _check_verbatim(description, source)
    return out


def check_on_page(posting: JobPosting, page_text: str, page_title: str) -> list[str]:
    """Rule 6: every word of the title and the company is on the page the user saw.

    The page's words are those of `page_text` plus `page_title`; words are `WORD` matches,
    casefolded. A company taken from the URL isn't checked. The problems hold no page text.
    """
    seen = {w.casefold() for w in WORD.findall(page_text)} | {w.casefold() for w in WORD.findall(page_title)}
    fields = [("title", posting.title)]
    if "company-from-url" not in posting.extract_flags:
        fields.append(("company", posting.company))
    out = []
    for name, value in fields:
        words = [w.casefold() for w in WORD.findall(value)]
        missing = sum(w not in seen for w in words)
        if missing:
            out.append(
                f"{name} not on the page you saw ({missing} of {len(words)} words missing); "
                "the job data may be for another job"
            )
    return out


def check_output(text: str, source: Source | None = None) -> list[str]:
    """Every problem found, in the order of the rules 1-5; empty list = fine. Never raises."""
    try:
        return _check(text, source)
    except Exception as error:  # a bad input must give a problem, not a crash
        return [f"the check itself failed: {type(error).__name__}"]
