"""The source plugins (`scout/sources/`): the contract, the registry, each format.

One made-up clip per plugin format (`tests/fixtures/sources/`, and `pages/` for the older ones); layout
variants are small hand-made clips.
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from scout import paths, pipeline, sites, sources
from scout.check import check_on_page, check_output
from scout.config import load
from scout.extract import ExtractError, extract
from scout.flags import find_flags
from scout.protocol import Clip, StoredClip, posting_key
from scout.render import description_markdown, render
from scout.sources.base import Draft, heading, on_host
from tests.conftest import load_clip, load_fixture

BODY = ["Your tasks", "You build and run the services our customers use every day. " * 6]
DESCRIPTION = "<p>" + "A solid description sentence. " * 15 + "</p>"


def make(url, lines=(), tab="", job=None) -> StoredClip:
    clip = Clip(
        protocol=1, url=url, page_title=tab, referrer="", trigger="button",
        captured_at=datetime(2026, 12, 23, tzinfo=timezone.utc),
        job_postings=[] if job is None else [job], page_text="\n".join(lines),
    )
    return StoredClip(format=1, key=posting_key(url), received_at=datetime(2026, 12, 23, 1, tzinfo=timezone.utc), clip=clip)


def job(company, title="Dev"):
    return {"@type": "JobPosting", "title": title, "hiringOrganization": {"name": company}, "description": DESCRIPTION}


def plugin_for(url: str) -> str:
    return sources.name(sources.pick(url))


# --- the registry ---


@pytest.mark.parametrize("url, plugin", [
    ("https://de.indeed.com/viewjob?jk=1", "indeed"),
    ("https://indeed.com/viewjob?jk=1", "indeed"),
    ("https://job-boards.eu.greenhouse.io/acme/jobs/1", "greenhouse"),
    ("https://zo.wd3.myworkdayjobs.com/en-US/Zephyr/job/x", "workday"),
    ("https://www.solactive.com/vacancy/1/", "solactive"),
    ("https://jobs.lever.co/acme/1", "ats"),
    ("https://join.com/companies/acme/1", "ats"),
    ("https://acme.jobs.personio.de/job/1", "ats"),
    ("https://jobs.tarnwerk.example/en_US/externaljobs/JobDetail/1", "company_site"),
    ("https://unknown.example/jobs/1", "standard"),
    ("https://notindeed.com/viewjob?jk=1", "standard"),
    ("https://indeed.com.evil.example/viewjob", "standard"),
    ("http://[::1", "standard"),  # no readable host
])
def test_pick(scout_paths, url, plugin):
    paths.COMPANY_SITES.write_text("jobs.tarnwerk.example = Tarnwerk\n", encoding="utf-8")  # the example list has no entries
    assert plugin_for(url) == plugin


def test_every_plugin_file_is_registered():
    files = {p.stem for p in Path(sources.__file__).parent.glob("*.py")} - {"__init__", "base"}
    assert files == {sources.name(p) for p in (*sources.PLUGINS, sources.DEFAULT)}


def test_no_host_belongs_to_two_plugins(scout_paths):
    hosts = {entry.partition("/")[0] for entry in sites.load()}
    hosts |= {"acme." + host for host in hosts}
    for host in hosts:
        claims = [sources.name(p) for p in sources.PLUGINS if p.handles(host)]
        assert len(claims) <= 1, (host, claims)


# --- the core trusts no plugin ---


class Broken:
    """Stands in for a plugin module; `result` is what `read` returns, or raises."""

    __name__ = "scout.sources.broken"

    def __init__(self, result):
        self.result = result

    def handles(self, host):
        return host == "broken.example"

    def read(self, clip):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def broken(monkeypatch):
    def install(result):
        monkeypatch.setattr(sources, "PLUGINS", (Broken(result), *sources.PLUGINS))
        return make("https://broken.example/1", BODY, tab="Dev")
    return install


def refusal(stored) -> str:
    with pytest.raises(ExtractError) as err:
        extract(stored)
    return err.value.reason


def test_a_crash_refuses_the_clip_and_never_quotes_the_page(broken):
    assert refusal(broken(IndexError("secret page words"))) == "the broken plugin failed: IndexError"


def test_a_plugins_own_reason_names_the_plugin(broken):
    assert refusal(broken(sources.SourceError("no title line"))) == "broken: no title line"


@pytest.mark.parametrize("description", [
    {"description_text": "A nicer text than the page has. " * 10},
    {"description_html": DESCRIPTION},  # the clip has no job data
])
def test_a_changed_description_is_refused(broken, description):
    stored = broken(Draft(title="Dev", company="Acme", **description))
    assert refusal(stored) == "the broken plugin changed the description"


def test_a_part_of_the_page_text_is_a_fine_description(broken):
    assert extract(broken(Draft(title="Dev", company="Acme", description_text=BODY[1]))).description_text == BODY[1]


@pytest.mark.parametrize("draft", [
    Draft(title="Dev", company="Acme"),
    Draft(title="Dev", company="Acme", description_text=BODY[1], description_html=DESCRIPTION),
])
def test_exactly_one_description(broken, draft):
    assert refusal(broken(draft))


def test_a_broken_plugin_leaves_the_others_alone(broken):
    broken(IndexError())
    assert extract(load_clip("sources/indeed")).company == "q7ledger.net GmbH"


# --- each format, on a fixture clip, through every check ---


@pytest.mark.parametrize("name, plugin, title, company, flags", [
    ("sources/indeed", "indeed", "Junior Application Developer (m/w/d) english", "q7ledger.net GmbH",
     ["description-from-page-text"]),
    ("sources/workday", "workday", "Junior Embedded Software Engineer (d/m/w)", "Zephyr Orbital Systems GmbH", []),
    ("sources/company-site", "company_site", "Senior Web Developer (w/m/d) Python, Vue, Azure", "Tarnwerk",
     ["company-from-url", "description-from-page-text"]),
    ("sources/solactive", "solactive", "Senior Software Engineer with data focus (m/f/d)", "Solactive",
     ["company-from-url", "description-from-page-text"]),
    ("pages/greenhouse-managed", "greenhouse", "Senior Backend Engineer (Platform)", "quillstack_managed_posts",
     ["company-from-url", "description-from-page-text"]),
])
def test_real_clip(scout_paths, name, plugin, title, company, flags):
    paths.COMPANY_SITES.write_text("jobs.tarnwerk.example = Tarnwerk\n", encoding="utf-8")  # the example list has no entries
    stored = load_clip(name) if name.startswith("sources/") else load_fixture(name)
    assert plugin_for(stored.clip.url) == plugin
    posting = extract(stored)
    assert (posting.title, posting.company, posting.extract_flags) == (title, company, flags)
    assert check_on_page(posting, stored.clip.page_text, stored.clip.page_title) == []
    text = render(posting, find_flags(description_markdown(posting), load().parse))
    assert check_output(text, pipeline._source(posting)) == []


def test_indeed_clip_through_the_pipeline(scout_paths):
    clip = paths.INBOX / "20261215-105001-a.json"
    clip.write_text(load_clip("sources/indeed").model_dump_json(), encoding="utf-8")
    outcome = pipeline.process_clip(clip).posting
    assert outcome.outcome == "written"
    assert outcome.path == "companies/q7ledger-net/junior-application-developer-m-w-d-english/job-description.md"


# --- indeed ---


INDEED = "https://de.indeed.com/viewjob?jk=1"


@pytest.mark.parametrize("before", [
    [],
    ["Weiter zur Übersicht", "Startseite", "Suchen"],
    ["Diese Stellenanzeige ist auf Indeed abgelaufen", "Mögliche Gründe: …"],
])
def test_indeed_title_line_is_found_wherever_it_is(before):
    lines = [*before, "Dev (m/w/d)", "Acme GmbH", "·", "4.2", "50667 Köln", *BODY]
    posting = extract(make(INDEED, lines, tab="Dev (m/w/d) - 50667 Köln - Indeed.com"))
    assert (posting.title, posting.company) == ("Dev (m/w/d)", "Acme GmbH")
    assert posting.extract_flags == ["description-from-page-text"]


def test_indeed_title_with_a_dash_is_kept_whole():
    lines = ["Dev", "Dev - Platform", "Acme GmbH", "Berlin", *BODY]
    posting = extract(make(INDEED, lines, tab="Dev - Platform - Berlin - Indeed.com"))
    assert (posting.title, posting.company) == ("Dev - Platform", "Acme GmbH")


@pytest.mark.parametrize("line, place", [
    ("Berlin", "Berlin"), ("50667 Köln", "50667 Köln"), ("Domstr. 1, 50667 Köln", "50667 Köln"),
])
def test_indeed_place_is_not_taken_for_the_employer(line, place):
    stored = make(INDEED, ["Dev", line, *BODY], tab=f"Dev - {place} - Indeed.com")
    assert refusal(stored) == "indeed: the page names no employer"


def test_indeed_employer_named_after_its_city_is_kept():
    stored = make(INDEED, ["Dev", "Zirkus Berlin", "Berlin", *BODY], tab="Dev - Berlin - Indeed.com")
    assert extract(stored).company == "Zirkus Berlin"


@pytest.mark.parametrize("lines, tab", [
    (["Jobs finden", *BODY], "Python Jobs in Berlin | Indeed"),
    (["Dev"], "Dev - Berlin - Indeed.com"),  # nothing after the title
    ([], ""),
])
def test_indeed_unknown_layout_is_refused(lines, tab):
    assert refusal(make(INDEED, lines, tab)).startswith("indeed: can't find the job title")


def test_indeed_job_data_wins():
    assert extract(make(INDEED, ["x"], tab="Tab", job=job("Acme"))).company == "Acme"


# --- workday ---


@pytest.mark.parametrize("company, page, want", [
    ("417K Zephyr Orbital Systems GmbH", "Zephyr Orbital Systems GmbH", "Zephyr Orbital Systems GmbH"),
    ("7Q Deutschland GmbH", "Work at (7Q) Deutschland GmbH", "7Q Deutschland GmbH"),  # on the page: a name
    ("Zephyr 417K", "Zephyr", "Zephyr 417K"),  # only a first word
    ("1000", "Dev", "1000"),  # nothing would be left
])
def test_workday_code_is_dropped_only_when_the_page_never_shows_it(company, page, want):
    stored = make("https://acme.wd3.myworkdayjobs.com/x/job/1", [page], tab="Dev", job=job(company))
    assert extract(stored).company == want


def test_workday_company_from_the_subdomain():
    posting = extract(make("https://acme.wd3.myworkdayjobs.com/x/job/1", BODY, tab="Dev"))
    assert (posting.company, "company-from-url" in posting.extract_flags) == ("acme", True)


# --- solactive ---


@pytest.mark.parametrize("lines", [
    ["Careers", "Open positions", *BODY],
    ["Share this job", *BODY],
    ["Technologies", "Dev", "Berlin", "Share this job", *BODY],  # no employment type: a new layout
])
def test_solactive_unknown_layout_is_refused(lines):
    stored = make("https://www.solactive.com/vacancy/1/", lines, tab="Vacancy")
    assert refusal(stored).startswith("solactive: can't find the job title")


# --- company_site ---


def test_company_site_uses_the_listed_name_and_job_data_wins(scout_paths):
    paths.COMPANY_SITES.write_text("careers.acme.example = Acme Labs\n", encoding="utf-8")
    url = "https://careers.acme.example/jobs/1"
    posting = extract(make(url, ["Dev", *BODY], tab="Dev"))
    assert (posting.company, "company-from-url" in posting.extract_flags) == ("Acme Labs", True)
    posting = extract(make(url, ["Dev"], tab="Dev", job=job("Acme GmbH")))
    assert (posting.company, posting.extract_flags) == ("Acme GmbH", [])


@pytest.mark.parametrize("tab, want", [
    ("Dev - Job Detail | Careers - Acme", "Dev"),
    ("Dev", "Dev"),
    ("Vacancy at Acme", "Vacancy at Acme"),  # no such line on the page: the tab title stays
])
def test_company_site_title(scout_paths, tab, want):
    paths.COMPANY_SITES.write_text("acme.example = Acme\n", encoding="utf-8")
    assert extract(make("https://acme.example/1", ["Dev", *BODY], tab=tab)).title == want


# --- greenhouse ---


def test_job_application_tab_is_greenhouses_format_only():
    tab = "Job Application for Dev at Acme"
    assert extract(make("https://boards.greenhouse.io/acme/jobs/1", BODY, tab=tab)).title == "Dev"
    assert extract(make("https://acme.teamtailor.com/jobs/1", BODY, tab=tab)).title == tab


# --- helpers ---


def test_on_host():
    assert on_host("de.indeed.com", ("indeed.com",))
    assert not on_host("myindeed.com", ("indeed.com",))
    assert not on_host("", ("indeed.com",))


@pytest.mark.parametrize("lines, tab, want", [
    (["Dev", "Dev - Platform"], "Dev - Platform - Berlin", 1),  # the longest
    (["Dev", "x", "Dev"], "Dev | Acme", 0),  # the first of equals
    (["Dev"], "Developer - Acme", None),
    (["Dev"], "Dev-Ops", None),
    ([], "Dev", None),
])
def test_heading(lines, tab, want):
    assert heading(lines, tab) == want
