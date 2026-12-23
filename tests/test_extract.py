from datetime import datetime, timezone

import pytest

from scout.extract import ExtractError, extract
from scout.posting import JobPosting, Location, Salary
from scout.protocol import Clip, StoredClip, posting_key
from tests.conftest import FIXTURES, load_fixture

LONG = "<p>" + "A solid description sentence. " * 15 + "</p>"
REAL = sorted(p.name[: -len("-v0.json")] for p in (FIXTURES / "pages").glob("*-v0.json"))


def make(job=None, url="https://example.com/jobs/1", page_title="Page", page_text=""):
    clip = Clip(
        protocol=1, url=url, page_title=page_title, referrer="", trigger="auto",
        captured_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        job_postings=[] if job is None else [job], page_text=page_text,
    )
    return StoredClip(
        format=1, key=posting_key(url), received_at=datetime(2026, 12, 1, 1, tzinfo=timezone.utc), clip=clip
    )


def job(**extra):
    return {"@type": "JobPosting", "title": "Dev", "hiringOrganization": {"name": "Acme"}, "description": LONG, **extra}


def test_ashby_applied():
    p = extract(load_fixture("ashby-applied"))
    assert p.title == "Senior Applied ML Engineer"
    assert p.company == "Nimbulon"
    assert p.posting_id == "5b7e2c94-0a1d-4f3e-9c62-7d8a41f0b2e5"
    assert str(p.date_posted) == "2026-12-01"
    assert p.employment_types == ["Full time"]
    assert p.workplace == "not stated"
    assert len(p.locations) == 9
    assert p.locations[0] == Location(city="Munich", region="Bavaria", country="Germany")
    assert p.salary is None
    assert p.extract_flags == []
    assert p.description_source == "job-posting-data"
    assert p.site == "jobs.ashbyhq.com"


def test_telecommute():
    assert extract(make(job(jobLocationType="TELECOMMUTE"))).workplace == "remote"
    assert extract(make(job(jobLocationType=["X", "TELECOMMUTE"]))).workplace == "remote"


def test_salary():
    value = {"minValue": 1000, "maxValue": 2000, "unitText": "YEAR"}
    s = extract(make(job(baseSalary={"currency": "CHF", "value": value}))).salary
    assert s == Salary(currency="CHF", min=1000, max=2000, unit="YEAR")
    assert extract(make(job(baseSalary=5000))).salary == Salary(min=5000)
    assert extract(make(job(baseSalary="lots"))).salary is None


def test_company_as_string():
    assert extract(make(job(hiringOrganization="Beta"))).company == "Beta"


def test_double_escaped_description():
    p = extract(make(job(description=LONG.replace("<", "&lt;").replace(">", "&gt;"))))
    assert p.description_html == LONG


def test_identifier_and_dates():
    p = extract(make(job(identifier=42, datePosted="2026-10-27T08:00:00Z", validThrough="soon")))
    assert p.posting_id == "42"
    assert str(p.date_posted) == "2026-10-27"
    assert p.valid_through is None


def test_locations_dedupe_and_string():
    loc = {"address": {"addressLocality": "Bonn", "addressCountry": {"name": "Germany"}}}
    p = extract(make(job(jobLocation=[loc, loc, {"address": {"addressLocality": ""}}, {"address": "Köln"}])))
    assert p.locations == [Location(city="Bonn", country="Germany"), Location(city="Köln")]


def test_fallback_company_from_url():
    p = extract(make(url="https://acme.teamtailor.com/jobs/1-dev", page_title="Dev job", page_text="word " * 100))
    assert p.company == "acme"
    assert p.title == "Dev job"
    assert p.description_source == "page-text"
    assert p.description_html is None and p.description_text
    assert p.extract_flags == ["company-from-url", "description-from-page-text"]


@pytest.mark.parametrize("url,company", [
    ("https://jobs.lever.co/foo/abc", "foo"),
    ("https://join.com/companies/bar/123-x", "bar"),
    ("https://baz.jobs.personio.de/job/1", "baz"),
])
def test_url_rules(url, company):
    assert extract(make(url=url, page_title="T", page_text="word " * 100)).company == company


def test_unknown_host_without_job_data():
    with pytest.raises(ExtractError, match="no company name"):
        extract(make(url="https://unknown.example/x", page_title="T", page_text="word " * 100))


def test_short_description():
    with pytest.raises(ExtractError):
        extract(make(job(description="<p>too short</p>")))


def test_title_wrong_type_without_page_title():
    with pytest.raises(ExtractError):
        extract(make(job(title={"x": 1}), page_title=""))
    assert extract(make(job(title={"x": 1}), page_title="Fallback")).title == "Fallback"


def test_deterministic():
    s = load_fixture("ashby-applied")
    assert extract(s) == extract(s)


def test_model_rejects_both_descriptions():
    p = extract(make(job()))
    with pytest.raises(ValueError):
        JobPosting(**{**p.model_dump(), "description_text": "x" * 300})


@pytest.mark.parametrize("name", REAL)
def test_real_fixtures(name):
    stored = load_fixture(f"pages/{name}")
    try:
        p = extract(stored)
    except ExtractError as err:
        assert not stored.clip.job_postings, err.reason
        print(f"{name}: rejected {err.reason}")
        return
    assert isinstance(p, JobPosting)
    print(f"{name}: ok {p.title} · {p.company} {p.extract_flags}")


# --- titles from the tab, whitespace in title and company ---


GREENHOUSE = "https://job-boards.greenhouse.io/acme/jobs/1"
TEXT = "word " * 100


def test_job_application_tab_title_gives_the_title():
    tab = "Job Application for Senior Software Engineer (Backend) at Acme_managed_posts"
    p = extract(make(url=GREENHOUSE, page_title=tab, page_text=TEXT))
    assert p.title == "Senior Software Engineer (Backend)"
    assert p.company == "acme"


def test_job_application_is_case_insensitive_and_takes_the_last_at():
    tab = "JOB APPLICATION FOR Engineer at Scale at Acme"
    assert extract(make(url=GREENHOUSE, page_title=tab, page_text=TEXT)).title == "Engineer at Scale"


def test_job_application_in_job_data_stays_unchanged():
    title = "Job Application for Senior Engineer at Acme"
    assert extract(make(job(title=title), page_title="Other tab")).title == title


@pytest.mark.parametrize("tab", [
    "Senior Engineer at Acme", "Job Application for Engineer", "Apply: Job Application for X at Y",
])
def test_other_tab_titles_are_unchanged(tab):
    assert extract(make(url=GREENHOUSE, page_title=tab, page_text=TEXT)).title == tab


def test_tab_title_used_when_job_data_has_no_title():
    tab = "Job Application for Data Engineer at Acme"
    assert extract(make(job(title=None), url=GREENHOUSE, page_title=tab)).title == "Data Engineer"


@pytest.mark.parametrize("raw,want", [
    ("Senior\n  Engineer", "Senior Engineer"),
    ("  Senior\t\tEngineer \r\n(m/w/d)  ", "Senior Engineer (m/w/d)"),
    ("Senior  Engineer", "Senior Engineer"),
])
def test_whitespace_in_job_data_title_and_company_collapses(raw, want):
    p = extract(make(job(title=raw, hiringOrganization={"name": raw})))
    assert p.title == want
    assert p.company == want


def test_whitespace_in_tab_title_collapses():
    p = extract(make(url=GREENHOUSE, page_title="Senior\n  Engineer", page_text=TEXT))
    assert p.title == "Senior Engineer"
    tab = "Job Application for\nSenior\n  Engineer\nat Acme"
    assert extract(make(url=GREENHOUSE, page_title=tab, page_text=TEXT)).title == "Senior Engineer"


def test_greenhouse_fixture_title():
    p = extract(load_fixture("pages/greenhouse-managed"))
    assert p.title == "Senior Backend Engineer (Platform)"
    assert p.company == "quillstack_managed_posts"
    assert p.extract_flags == ["company-from-url", "description-from-page-text"]


@pytest.mark.parametrize("raw,want", [
    ("Backend &amp; Cloud Engineer", "Backend & Cloud Engineer"),
    ("Muster Meyer GmbH &amp; Co. KG", "Muster Meyer GmbH & Co. KG"),
    ("Entwickler&nbsp;(m/w/d)", "Entwickler (m/w/d)"),
    ("M&uuml;ller &#38; S&ouml;hne", "Müller & Söhne"),
    ("R&amp;amp;D", "R&amp;D"),  # decoded once only
    ("AT&T", "AT&T"),  # a bare & stays
])
def test_entities_in_job_data_title_and_company_are_decoded(raw, want):
    p = extract(make(job(title=raw, hiringOrganization={"name": raw})))
    assert p.title == want
    assert p.company == want


def test_entities_in_company_as_string_are_decoded():
    assert extract(make(job(hiringOrganization="Smith &amp; Co"))).company == "Smith & Co"


def test_tab_title_is_not_decoded():
    # The tab title is already the text the browser shows; only job data strings carry entities.
    p = extract(make(url=GREENHOUSE, page_title="R&amp;D Engineer", page_text=TEXT))
    assert p.title == "R&amp;D Engineer"
