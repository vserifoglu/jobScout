"""v0 clip -> v1 `StoredClip` (`scout/migrate.py`). Fixture text is untrusted data."""

import json
from datetime import datetime

import pytest

from conftest import FIXTURES, load_fixture
from scout.migrate import BERLIN, from_v0
from scout.protocol import MAX_PAGE_TEXT, StoredClip


def v0(**changes) -> dict:
    d = {
        "url": "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666",
        "title": "Engineer - Acme",
        "referrer": "https://www.google.com/",
        "clipped": "2026-07-01T09:30:00",
        "manual": False,
        "jobPosting": [{"@type": "JobPosting", "title": "Engineer"}],
        "text": "Engineer\nAcme\n",
    }
    d.update(changes)
    return d


def convert(d) -> StoredClip:
    return from_v0(json.dumps(d).encode("utf-8"))


def test_ashby_applied_fixture():
    raw = json.loads((FIXTURES / "ashby-applied-v0.json").read_bytes())
    stored = load_fixture("ashby-applied")
    assert isinstance(stored, StoredClip)
    assert stored.format == 1
    assert stored.key == "43a689dbc9cf47fa"
    assert stored.clip.trigger == "button"
    assert stored.received_at.isoformat() == "2026-12-01T22:41:35+01:00"
    assert stored.clip.captured_at == stored.received_at
    assert stored.clip.job_postings == raw["jobPosting"]
    assert stored.clip.url == raw["url"]
    assert stored.clip.page_title == raw["title"]
    assert stored.clip.referrer == raw["referrer"]
    assert stored.clip.page_text == raw["text"]
    # Survives the file round trip the server will make.
    assert StoredClip.model_validate_json(stored.model_dump_json()) == stored
    assert json.loads(stored.model_dump_json())["received_at"] == "2026-12-01T22:41:35+01:00"


def test_real_fixtures_convert():
    files = sorted((FIXTURES / "pages").glob("*-v0.json"))
    assert files
    for f in files:
        stored = load_fixture("pages/" + f.name.removesuffix("-v0.json"))
        assert stored.clip.protocol == 1


def test_manual_true_is_button():
    assert convert(v0(manual=True)).clip.trigger == "button"


def test_manual_false_is_auto():
    assert convert(v0(manual=False)).clip.trigger == "auto"


def test_clipped_is_berlin_time_summer_and_winter():
    summer = convert(v0(clipped="2026-07-01T09:30:00"))
    assert summer.received_at.isoformat() == "2026-07-01T09:30:00+02:00"
    winter = convert(v0(clipped="2026-01-15T09:30:00"))
    assert winter.received_at.isoformat() == "2026-01-15T09:30:00+01:00"
    assert winter.received_at == datetime(2026, 1, 15, 9, 30, tzinfo=BERLIN)


def test_fields_are_cut_like_the_addon_cuts_them():
    stored = convert(
        v0(
            title="t" * 2500,
            referrer="https://r.example/" + "r" * 5000,
            jobPosting=[{"n": i} for i in range(25)],
            text="x" * (MAX_PAGE_TEXT + 10),
        )
    )
    assert stored.clip.page_title == "t" * 2000
    assert len(stored.clip.referrer) == 4000
    assert stored.clip.job_postings == [{"n": i} for i in range(20)]
    assert len(stored.clip.page_text) == MAX_PAGE_TEXT


@pytest.mark.parametrize("body", [b"[]", b'"clip"', b"42", b"null"])
def test_not_a_dict_is_value_error(body):
    with pytest.raises(ValueError):
        from_v0(body)


def test_not_json_is_value_error():
    with pytest.raises(ValueError):
        from_v0(b"{not json")


def test_bad_url_is_value_error():
    with pytest.raises(ValueError):
        convert(v0(url="file:///etc/passwd"))
