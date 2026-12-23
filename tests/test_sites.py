"""Site list and ban list (`scout/sites.py`), on the copies `scout_paths` makes in tmp_path."""

import pytest

from scout import paths, sites


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://acme.jobs.personio.de/job/123", True),
        ("https://jobs.personio.de/job/123", True),
        ("https://www.xing.com/jobs/x-1", True),
        ("https://www.xing.com/feed/", False),
        ("https://www.linkedin.com/jobs/view/1", False),  # banned
        ("https://boards.greenhouse.io.evil.com/acme/jobs/1", False),
        ("https://evil-greenhouse.io/acme/jobs/1", False),
        ("about:debugging", False),
        ("ftp://jobs.lever.co/acme/1", False),
        ("https://JOBS.LEVER.CO/acme/1", True),
        ("https://www.youtube.com/", False),
        ("http://[::1", False),  # not a URL at all
    ],
)
def test_on_list(scout_paths, url, expected):
    assert sites.on_list(url) is expected


def test_listed_and_banned(scout_paths):
    with paths.SITES.open("a", encoding="utf-8") as f:
        f.write("\njobs.example-board.com\n")
    with paths.BANNED.open("a", encoding="utf-8") as f:
        f.write("\nexample-board.com\n")
    assert not sites.on_list("https://jobs.example-board.com/1")
    assert "jobs.example-board.com" not in sites.load()


def test_load_reads_fresh_and_skips_comments(scout_paths):
    paths.SITES.write_text("# comment\n\n  Jobs.Lever.CO  \nxing.com/jobs\nlinkedin.com/jobs\n", encoding="utf-8")
    assert sites.load() == ["jobs.lever.co", "xing.com/jobs"]
    paths.SITES.write_text("join.com\n", encoding="utf-8")
    assert sites.load() == ["join.com"]


def test_load_crlf_and_no_trailing_newline(scout_paths):
    paths.SITES.write_bytes(b"# job sites\r\njobs.lever.co\r\n\r\nxing.com/jobs")
    assert sites.load() == ["jobs.lever.co", "xing.com/jobs"]


def test_missing_lists(scout_paths):
    paths.BANNED.unlink()
    assert sites.banned() == []
    assert not sites.is_banned("www.linkedin.com")
    paths.SITES.unlink()
    assert sites.load() == []
    assert not sites.on_list("https://jobs.lever.co/acme/1")


def test_is_banned(scout_paths):
    assert "linkedin.com" in sites.banned()
    assert sites.is_banned("linkedin.com")
    assert sites.is_banned("www.linkedin.com")
    assert sites.is_banned("WWW.LinkedIn.com")
    assert not sites.is_banned("notlinkedin.com")
    assert not sites.is_banned("linkedin.com.evil.example")


COMPANIES = """# comment = not an entry
acme.example = Acme Labs
jobs.acme.example = Acme = Jobs
UPPER.example=Upper

no name line
empty.example =
"""


@pytest.mark.parametrize("host, name", [
    ("acme.example", "Acme Labs"),
    ("www.acme.example", "Acme Labs"),
    ("jobs.acme.example", "Acme = Jobs"),  # the more specific entry; only the first "=" splits
    ("upper.example", "Upper"),
    ("notacme.example", None),
    ("empty.example", None),
    ("# comment", None),
    ("", None),
])
def test_company_name(scout_paths, host, name):
    paths.COMPANY_SITES.write_text(COMPANIES, encoding="utf-8")
    assert sites.company_name(host) == name


def test_company_name_without_a_list(scout_paths):
    paths.COMPANY_SITES.unlink()
    assert sites.company_name("acme.example") is None


def test_every_line_of_the_company_list_is_an_entry(scout_paths):
    # The example list has no entry (only a comment), so this test writes the list it checks.
    paths.COMPANY_SITES.write_text("# a list\nacme.example = Acme Labs\nupper.example = Upper\n", encoding="utf-8")
    lines = paths.COMPANY_SITES.read_text(encoding="utf-8").splitlines()
    entries = [line for line in lines if line.strip() and not line.startswith("#")]
    assert entries
    for line in entries:
        host, _, name = (part.strip() for part in line.partition("="))
        assert sites.company_name(host) == name
