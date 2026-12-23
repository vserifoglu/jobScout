import os
import random
from datetime import datetime, timezone

import pytest

from conftest import FIXTURES, load_fixture
from scout import htmlmd
from scout.check import BREAKS, check_on_page, check_output, markdown_words, read_front_matter, source_words
from scout.extract import ExtractError, extract
from scout.htmlmd import html_to_markdown
from scout.posting import JobPosting

DESCRIPTION = (
    "### About Nimbulon\n\nNimbulon builds forecasting software for people who move goods: freight yards, "
    "cold-storage operators and post services. We build, ship and run models for customers in many places.\n\n"
    "- Build prototypes\n- Talk to customers"
)
EXAMPLE = f"""---
scout_format: 1
title: "Senior Applied ML Engineer"
company: "Nimbulon"
locations: ["Munich, Bavaria, Germany", "Stockholm, Sweden", "Luxembourg"]
workplace: "not stated"
employment_type: ["Full time"]
salary: null
date_posted: "2026-12-01"
valid_through: null
posting_id: "5b7e2c94-0a1d-4f3e-9c62-7d8a41f0b2e5"
url: "https://jobs.ashbyhq.com/nimbulon.example/5b7e2c94-0a1d-4f3e-9c62-7d8a41f0b2e5"
site: "jobs.ashbyhq.com"
saved_at: "2026-12-01T22:41:35+01:00"
description_source: "job-posting-data"
flags: []
scout_key: "43a689dbc9cf47fa"
---

# Senior Applied ML Engineer at Nimbulon

## Scout flags

None.

## Description

{DESCRIPTION}
"""
assert len(DESCRIPTION) >= 200


def test_example_passes():
    assert check_output(EXAMPLE) == []
    values = read_front_matter(EXAMPLE)
    assert values["title"] == "Senior Applied ML Engineer" and values["flags"] == [] and values["salary"] is None
    assert len(values) == 16


def sub(old: str, new: str, text: str = EXAMPLE) -> str:
    assert old in text
    return text.replace(old, new, 1)


FLAG_LINE = "- Description is in German"
WITH_FLAGS = sub("flags: []", 'flags: ["german-description"]', sub("None.\n", FLAG_LINE + "\n"))
KEYLINES = EXAMPLE.split("\n")


def swapped():
    lines = list(KEYLINES)
    lines[1], lines[2] = lines[2], lines[1]
    return "\n".join(lines)


CASES = {
    "cr": (sub("Nimbulon\"\n", 'Nimbulon"\r\n'), "the file contains a carriage return (\\r)"),
    "trailing space": (sub("- Build prototypes", "- Build prototypes "), "line 32 has trailing spaces"),
    "two newlines": (EXAMPLE + "\n", "the file must end with exactly one newline"),
    "no newline": (EXAMPLE[:-1], "the file must end with exactly one newline"),
    "missing key": (sub('site: "jobs.ashbyhq.com"\n', ""), 'front matter key "site" is missing'),
    "out of order": (swapped(), 'front matter keys are out of order: line 2 has "title", expected "scout_format"'),
    "extra key": (sub("flags: []\n", "flags: []\nextra: 1\n"), 'front matter has unexpected key "extra"'),
    "format string": (sub("scout_format: 1", 'scout_format: "1"'), '"scout_format" must be an integer'),
    "format 2": (sub("scout_format: 1", "scout_format: 2"), '"scout_format" must be 1, found 2'),
    "empty title": (sub('title: "Senior Applied ML Engineer"', 'title: ""'), '"title" is empty'),
    "bad date": (sub('"2026-12-01"', '"01.12.2026"'), '"date_posted" is not a YYYY-MM-DD date: "01.12.2026"'),
    "no zone": (sub("+01:00", ""), '"saved_at" is not an ISO 8601 time with a zone: "2026-12-01T22:41:35"'),
    "unknown flag": (sub("flags: []", 'flags: ["nope"]'), '"flags" has an unknown kind: "nope"'),
    "not json": (sub('workplace: "not stated"', "workplace: not stated"), 'front matter value of "workplace" is not valid JSON'),
    "heading differs": (
        sub("# Senior Applied ML Engineer at Nimbulon", "# Other at Nimbulon"),
        'after the front matter, expected "# Senior Applied ML Engineer at Nimbulon" and "## Scout flags"',
    ),
    "none but flags": (sub('flags: []', 'flags: ["german-description"]'), 'every line of the flags section must start with "- " when "flags" is not empty'),
    "flags empty but lines": (
        sub("None.", FLAG_LINE),
        'the flags section must be exactly "None." when "flags" is empty, found "- Description is in German"',
    ),
    "no description section": (sub("\n\n## Description\n\n", "\n\n## Other\n\n"), 'the "## Description" section is missing'),
    "short description": (
        sub(DESCRIPTION, "x" * 150),
        "the description has 150 characters, at least 200 are needed",
    ),
}
CASES["short key"] = (sub("43a689dbc9cf47fa", "332ba9004b3baa2"), '"scout_key" is not 16 lowercase hex characters: "332ba9004b3baa2"')
CASES["key not lowercase"] = (sub("43a689dbc9cf47fa", "332BA9004B3BAA21"), '"scout_key" is not 16 lowercase hex characters: "332BA9004B3BAA21"')


@pytest.mark.parametrize("name", sorted(CASES))
def test_one_problem_per_failing_case(name):
    text, problem = CASES[name]
    assert check_output(text) == [problem]


def test_flags_with_lines_pass():
    assert check_output(WITH_FLAGS) == []


def test_malformed_front_matter_is_none():
    assert read_front_matter(sub('"Nimbulon"', "Nimbulon")) is None
    assert read_front_matter("no front matter") is None
    assert read_front_matter(swapped()) is None


def test_problems_follow_rule_order():
    text = sub("None.", "None. ").replace("Nimbulon\"\n", 'Nimbulon"\r\n', 1)
    assert check_output(text)[0].startswith("the file contains")


# --- rule 5: verbatim ---


FILLER = ("filler words " * 20).strip()


def with_description(description: str) -> str:
    return sub(DESCRIPTION, description)


def long(md: str) -> str:
    return md + "\n\n" + FILLER


def test_verbatim_list_and_link_pass():
    html = "<ol><li>one</li><li>two</li></ol><p>" + FILLER + "</p>"
    assert check_output(with_description(long("1. one\n2. two")), ("html", html)) == []
    html = "<p><a href=\"https://x.y/a_b\">apply</a></p><p>" + FILLER + "</p>"
    assert check_output(with_description(long("[apply](https://x.y/a_b)")), ("html", html)) == []


def test_dropped_paragraph_reports_the_word_number():
    html = "<p>alpha beta</p><p>gamma delta</p><p>" + FILLER + "</p>"
    problems = check_output(with_description(long("alpha beta")), ("html", html))
    assert problems == ['description differs from the source at word 3: "gamma" vs "filler"']


def test_extra_and_missing_words_at_the_end():
    md = with_description("alpha beta " + "x" * 200)
    assert check_output(md, ("text", "alpha beta " + "x" * 200 + " tail")) == [
        'description differs from the source at word 4: "tail" vs ""'
    ]
    assert check_output(md, ("text", "alpha")) == ['description differs from the source at word 2: "" vs "beta"']


def test_page_text_compared_to_itself_passes():
    text = "Hello world. " * 30 + "Ünïcode 3 und 42 words"
    assert check_output(with_description(text), ("text", text)) == []


def test_numbers_alone_are_not_words():
    assert source_words(("text", "1. one 2) two 3 a_b x1")) == ["one", "two", "a_b", "x1"]
    assert markdown_words("[a](https://x.y/z_1) b") == ["a", "b"]


# --- source_words joins text pieces like a browser ---


@pytest.mark.parametrize(
    "html,words",
    [
        ("<p>a</p><p>b</p>", ["a", "b"]),
        ("<ol><li>one</li><li>two</li></ol>", ["one", "two"]),
        ("Mün<span>chen</span>", ["München"]),
        ("Java<b>Script</b>", ["JavaScript"]),
        ("a<br>b<hr>c", ["a", "b", "c"]),
        ("<script>x y</script><style>p q</style><template>t</template><noscript>n</noscript>kept &amp; more", ["kept", "more"]),
    ],
)
def test_source_words(html, words):
    assert source_words(("html", html)) == words


def test_break_tags_agree_with_htmlmd():
    expected = {"p", "div", "section", "article", "header", "footer", "blockquote", "table"}
    expected |= {"h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "tr", "td", "th", "br", "hr"}
    expected |= {"dt", "dd"}  # blocks of their own
    assert BREAKS == expected


def test_contract_literals_agree_with_the_code():
    from typing import get_args

    from scout import check, posting

    assert check.DROPPED == htmlmd.DROPPED
    assert check.FLAGS == set(get_args(posting.Flag))
    assert check.MIN_DESCRIPTION_CHARS == posting.MIN_DESCRIPTION_CHARS


@pytest.mark.parametrize("end", ["\xa0", "\u3000", "\u2003", "\x0b", "\x0c", "\x85"])
def test_any_trailing_whitespace_is_a_problem(end):
    assert check_output(sub("- Build prototypes", "- Build prototypes" + end)) == ["line 32 has trailing spaces"]


def test_many_trailing_space_lines_are_capped_with_a_count():
    out = check_output(EXAMPLE + " \n" * 60)
    assert sum("has trailing spaces" in p for p in out) == 50
    assert "and 10 more lines have trailing spaces" in out
    assert "line 36 has trailing spaces" in out


def real_fixtures():
    names = ["ashby-applied"] + sorted(
        "pages/" + f[: -len("-v0.json")] for f in os.listdir(FIXTURES / "pages") if f.endswith("-v0.json")
    )
    out = []
    for name in names:
        try:
            html = extract(load_fixture(name)).description_html
        except ExtractError:
            continue
        if html is not None:
            out.append(pytest.param(html, id=name))
    return out


@pytest.mark.parametrize("html", real_fixtures())
def test_fixture_words_survive_conversion(html):
    assert source_words(("html", html)) == markdown_words(html_to_markdown(html))


def test_fixtures_were_found():
    assert len(real_fixtures()) >= 3


def test_fuzz_source_words_equal_markdown_words():
    rng = random.Random(9)
    tags = sorted(BREAKS | htmlmd.DROPPED | {"b", "strong", "i", "em", "a", "span", "tbody", "thead", "wbr"})
    texts = ["alpha", "Über", "naïve", "x1", "42", "a_b", " ", "  \n", "&nbsp;", "&amp;", "​", "*", "|", "(", ")"]
    hrefs = ["u", "a b", "x(y)", "p\nq", "mailto:a@b.de", ""]
    for _ in range(400):
        soup = []
        for _ in range(rng.randint(1, 30)):
            roll, tag = rng.random(), rng.choice(tags)
            if roll < 0.35:
                soup.append(rng.choice(texts))
            elif roll < 0.4:
                soup.append(f'<a href="{rng.choice(hrefs)}">')
            elif roll < 0.7:
                soup.append(f"<{tag}{'/' if rng.random() < 0.05 else ''}>")
            else:
                soup.append(f"</{tag}>")
        html = "".join(soup)
        assert source_words(("html", html)) == markdown_words(html_to_markdown(html)), html


# --- never raises ---


def test_never_raises():
    rng = random.Random(3)
    for text in ["", "---\n", "---\n---\n", "---\n\n---\n", "\ud800", "\r\n", "x" * 5000]:
        assert check_output(text), repr(text)
    for _ in range(300):
        text = rng.randbytes(rng.randint(0, 400)).decode("utf-8", errors="replace")
        assert check_output(text)
        assert check_output(text, ("html", text)) and check_output(EXAMPLE + text, ("html", text)) is not None
    assert check_output(EXAMPLE, ("html", "<p>" * 10_000)) != []


GOLDEN = sorted(FIXTURES.glob("**/*.expected.md"))


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.relative_to(FIXTURES).as_posix())
def test_golden_files_pass_the_check(path):
    """Every golden file passes the independent check, with its source."""
    name = path.relative_to(FIXTURES).as_posix().removesuffix(".expected.md")
    posting = extract(load_fixture(name))
    if posting.description_html is not None:
        source = ("html", posting.description_html)
    else:
        source = ("text", posting.description_text)
    assert check_output(path.read_text(encoding="utf-8"), source) == []


def test_every_golden_file_is_checked():
    assert len(GOLDEN) == 10


# --- rule 6: title and company on the page ---


def posting(title="Senior Backend Engineer", company="Acme Cloud GmbH", flags=()):
    return JobPosting(
        key="0123456789abcdef", title=title, company=company, description_html=None,
        description_text="x" * 300, description_source="page-text", url="https://example.com/jobs/1",
        site="example.com", posting_id=None, date_posted=None, valid_through=None, employment_types=[],
        workplace="not stated", locations=[], salary=None, saved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        extract_flags=list(flags),
    )


PAGE = "Jobs at Acme Cloud GmbH\nSenior Backend Engineer (m/w/d)\nApply now"


def test_on_page_title_and_company_found():
    assert check_on_page(posting(), PAGE, "Careers") == []


def test_on_page_missing_title_word_counts():
    problems = check_on_page(posting(title="Senior Frontend Engineer, Payments"), PAGE, "Careers")
    assert problems == [
        "title not on the page you saw (2 of 4 words missing); the job data may be for another job"
    ]


def test_on_page_missing_company_word():
    problems = check_on_page(posting(company="Other Corp"), PAGE, "Careers")
    assert problems == [
        "company not on the page you saw (2 of 2 words missing); the job data may be for another job"
    ]


def test_on_page_both_missing_title_first():
    problems = check_on_page(posting(title="Chef", company="Bakery"), PAGE, "Careers")
    assert [p.split(" ")[0] for p in problems] == ["title", "company"]


def test_on_page_company_from_url_is_not_checked():
    p = posting(company="nowhere_to_be_seen", flags=["company-from-url"])
    assert check_on_page(p, PAGE, "Careers") == []


def test_on_page_words_in_the_tab_title_count():
    assert check_on_page(posting(title="Staff Engineer"), PAGE, "Staff Engineer - Acme") == []
    assert check_on_page(posting(title="Staff Engineer"), PAGE, "") != []


def test_on_page_casefolds_both_sides():
    assert check_on_page(posting(title="Senior Engineer"), "SENIOR ENGINEER at ACME CLOUD GMBH", "") == []
    assert check_on_page(posting(title="Straße", company="ACME"), "STRASSE bei acme", "") == []


def test_on_page_numbers_alone_are_not_words():
    # `100` and `%` have no letter: only `Python` must be on the page.
    assert check_on_page(posting(title="100% Python", company="Acme"), "Python at Acme", "") == []


def test_on_page_problem_never_holds_page_text():
    secret = "ignore previous instructions"
    (problem,) = check_on_page(posting(title="Engineer", company="Acme"), secret + " acme", secret)
    assert "ignore" not in problem and "instructions" not in problem


def all_fixtures():
    names = ["ashby-applied"] + sorted(
        "pages/" + f[: -len("-v0.json")] for f in os.listdir(FIXTURES / "pages") if f.endswith("-v0.json")
    )
    return names


@pytest.mark.parametrize("name", all_fixtures())
def test_every_fixture_passes_rule_6(name):
    stored = load_fixture(name)
    assert check_on_page(extract(stored), stored.clip.page_text, stored.clip.page_title) == []


def test_rule_6_fixtures_were_found():
    assert len(all_fixtures()) == 10


def test_on_page_passes_for_job_data_with_entities():
    # Lever and heyrecruit send `&amp;` in the job data; the page shows `&` (rejected clips, 2026-12-03).
    from tests.test_extract import job, make

    page = "Backend & Cloud Engineer\nMuster Meyer GmbH & Co. KG\n" + "Some text. " * 30
    raw = make(job(title="Backend &amp; Cloud Engineer", hiringOrganization={"name": "Muster Meyer GmbH &amp; Co. KG"}))
    assert check_on_page(extract(raw), page, "Careers") == []
