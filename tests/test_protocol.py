"""Protocol v1 models (`scout/protocol.py`), `posting_key` and `scout schema`."""

import importlib.util
import json
import shutil

import pytest
from pydantic import ValidationError

from scout import cli, paths
from scout.protocol import (
    MAX_PAGE_TEXT,
    Clip,
    ClipOutcome,
    ClipResult,
    ParseSummary,
    PostingResult,
    StoredClip,
    posting_key,
)


def valid_clip() -> dict:
    return {
        "protocol": 1,
        "url": "https://jobs.ashbyhq.com/acme/1234",
        "page_title": "Engineer - Acme",
        "referrer": "https://www.google.com/",
        "trigger": "auto",
        "captured_at": "2026-12-01T21:41:35.123Z",
        "job_postings": [{"@type": "JobPosting", "title": "Engineer"}],
        "page_text": "Engineer\nAcme\n",
    }


def validate(d: dict) -> Clip:
    return Clip.model_validate_json(json.dumps(d))


def test_valid_clip_passes():
    clip = validate(valid_clip())
    assert clip.protocol == 1
    assert clip.trigger == "auto"
    assert clip.captured_at.utcoffset() is not None
    assert clip.job_postings == [{"@type": "JobPosting", "title": "Engineer"}]


def _without(field):
    d = valid_clip()
    del d[field]
    return d


def _with(**changes):
    d = valid_clip()
    d.update(changes)
    return d


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(_without("page_text"), id="missing field"),
        pytest.param(_with(extra="x"), id="extra field"),
        pytest.param(_with(protocol=2), id="protocol 2"),
        pytest.param(_with(protocol="1"), id="protocol as string"),
        pytest.param(_with(trigger="manual"), id="trigger manual"),
        pytest.param(_with(url="file:///x"), id="file url"),
        pytest.param(_with(captured_at="2026-12-01T22:41:35"), id="no time zone"),
        pytest.param(_with(job_postings=[{}] * 21), id="21 job postings"),
        pytest.param(_with(page_text="x" * (MAX_PAGE_TEXT + 1)), id="page text too long"),
    ],
)
def test_invalid_clip_fails(bad):
    with pytest.raises(ValidationError):
        validate(bad)


def test_limits_are_inclusive():
    validate(_with(job_postings=[{}] * 20, page_text="x" * MAX_PAGE_TEXT))


# --- posting_key ---------------------------------------------------------------

ASHBY = "https://jobs.ashbyhq.com/nimbulon.example/5b7e2c94-0a1d-4f3e-9c62-7d8a41f0b2e5"
LEVER = "https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666"
GH_1 = "https://acme.example/careers?gh_jid=4001"
GH_2 = "https://acme.example/careers?gh_jid=4002"

URLS = [
    ASHBY,
    ASHBY + "/",
    ASHBY + "/application",
    ASHBY + "?utm_source=g#x",
    ASHBY + "/application?UTM_medium=x&utm_source=g",
    LEVER,
    LEVER + "/apply",
    LEVER + "/apply/",
    GH_1,
    GH_1 + "&utm_campaign=x#top",
    GH_2,
    "https://acme.example/jobs?b=2&a=1",
]


def test_posting_key_ashby_variants_are_one_posting():
    key = posting_key(ASHBY)
    assert key == "43a689dbc9cf47fa"
    for url in (ASHBY + "/", ASHBY + "/application", ASHBY + "?utm_source=g#x"):
        assert posting_key(url) == key


def test_posting_key_lever_apply_is_one_posting():
    assert posting_key(LEVER + "/apply") == posting_key(LEVER) == "315d9fdccdc81fbd"


def test_posting_key_other_query_parameters_count():
    assert posting_key(GH_1) == "87c091de41fc52e4"
    assert posting_key(GH_2) == "ef8cd2352e98a628"
    assert posting_key(GH_1) != posting_key(GH_2)
    assert posting_key(GH_1 + "&utm_campaign=x#top") == posting_key(GH_1)


@pytest.mark.parametrize("url", URLS)
def test_posting_key_is_16_lowercase_hex(url):
    key = posting_key(url)
    assert len(key) == 16
    assert all(c in "0123456789abcdef" for c in key)


@pytest.mark.parametrize("url", URLS)
def test_posting_key_equals_v0_clip_key(url):
    """Keys of stored v0 clips stay valid. serve.py is gone; the literal keys
    in the tests above keep pinning the same values after that."""
    serve_py = paths.ROOT / "serve.py"
    if not serve_py.exists():
        pytest.skip("serve.py has been removed")
    spec = importlib.util.spec_from_file_location("serve_for_keys", serve_py)
    serve = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(serve)
    assert posting_key(url) == serve.clip_key(url)


# --- round trips ---------------------------------------------------------------

POSTING = PostingResult(
    outcome="written",
    path="companies/acme/engineer/job-description.md",
    title="Engineer",
    company="Acme",
    flags=["instruction-like text"],
)


@pytest.mark.parametrize(
    "model",
    [
        pytest.param(
            StoredClip.model_validate_json(
                json.dumps(
                    {
                        "format": 1,
                        "key": "43a689dbc9cf47fa",
                        "received_at": "2026-12-01T22:41:35+01:00",
                        "clip": valid_clip(),
                    }
                )
            ),
            id="StoredClip",
        ),
        pytest.param(
            ClipResult(status="saved", file="clips/inbox/20261201-224135-43a689dbc9cf47fa.json", posting=POSTING),
            id="ClipResult with posting",
        ),
        pytest.param(
            ParseSummary(
                results=[
                    ClipOutcome(clip="clips/done/20261201-224135-43a689dbc9cf47fa.json", posting=POSTING),
                    ClipOutcome(
                        clip="clips/rejected/20261201-224136-87c091de41fc52e4.json",
                        posting=PostingResult(outcome="rejected", reason="no job posting found"),
                    ),
                ]
            ),
            id="ParseSummary",
        ),
    ],
)
def test_round_trip(model):
    again = type(model).model_validate_json(model.model_dump_json())
    assert again == model


def test_stored_clip_key_must_be_16_hex():
    d = {"format": 1, "key": "332BA9004B3BAA21", "received_at": "2026-12-01T22:41:35+01:00", "clip": valid_clip()}
    with pytest.raises(ValidationError):
        StoredClip.model_validate_json(json.dumps(d))


# --- scout schema --------------------------------------------------------------

SCHEMA_FILES = {
    "clip.schema.json",
    "clip-result.schema.json",
    "clip-error.schema.json",
    "stored-clip.schema.json",
    "health.schema.json",
}


@pytest.fixture
def schema_folder(tmp_path, monkeypatch):
    folder = tmp_path / "protocol"
    shutil.copytree(paths.PROTOCOL_SCHEMAS, folder)
    monkeypatch.setattr(paths, "PROTOCOL_SCHEMAS", folder)
    return folder


def test_schema_then_check_passes(schema_folder, capsys):
    for f in schema_folder.iterdir():
        f.unlink()
    assert cli.main(["schema", "--check"]) == 1
    assert cli.main(["schema"]) == 0
    assert {f.name for f in schema_folder.iterdir()} == SCHEMA_FILES
    capsys.readouterr()
    assert cli.main(["schema", "--check"]) == 0
    assert capsys.readouterr().out == ""
    for f in schema_folder.iterdir():
        text = f.read_text(encoding="utf-8")
        assert text.endswith("}\n")
        assert json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n" == text


def test_schema_check_names_the_file_that_differs(schema_folder, capsys):
    cli.main(["schema"])
    (schema_folder / "health.schema.json").write_text("{}\n", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["schema", "--check"]) == 1
    out = capsys.readouterr().out
    assert "health.schema.json" in out
    assert "clip.schema.json" not in out
    assert (schema_folder / "health.schema.json").read_text(encoding="utf-8") == "{}\n"


def test_committed_schemas_are_current(capsys):
    """The files in extension/protocol/ match the models (the add-on's copy of the contract)."""
    assert {f.name for f in paths.PROTOCOL_SCHEMAS.glob("*.schema.json")} == SCHEMA_FILES
    assert cli.main(["schema", "--check"]) == 0, capsys.readouterr().out
