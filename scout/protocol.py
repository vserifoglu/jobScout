"""Protocol v1 between the Firefox add-on and the scout server, as strict pydantic models.

This file is the source of truth for the contract described in `extension/PROTOCOL.md`.
The JSON Schema files in `extension/protocol/` are generated from these models by
`scout schema`; don't edit them by hand.

Always validate raw bytes with `Model.model_validate_json(...)`: in strict mode only the
JSON path accepts ISO date strings.
"""

import hashlib
import re
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

PROTOCOL_VERSION = 1
STORED_FORMAT = 1
MAX_PAGE_TEXT = 1_500_000
MAX_BODY_BYTES = 8_000_000
Url = Annotated[str, StringConstraints(pattern=r"^https?://\S+$", max_length=4000)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Clip(Strict):
    protocol: Literal[1]
    url: Url
    page_title: Annotated[str, StringConstraints(max_length=2000)]
    referrer: Annotated[str, StringConstraints(max_length=4000)]
    trigger: Literal["auto", "button"]
    captured_at: AwareDatetime
    job_postings: Annotated[list[dict[str, Any]], Field(max_length=20)]
    page_text: Annotated[str, StringConstraints(max_length=MAX_PAGE_TEXT)]


class PostingResult(Strict):
    outcome: Literal["written", "already", "rejected", "error"]
    path: str | None = None        # <output folder>/<company>/<title>/job-description.md (written, already)
    title: str | None = None
    company: str | None = None
    flags: list[str] = []
    reason: str | None = None      # rejected, error


class ClipResult(Strict):
    status: Literal["saved", "duplicate", "not-listed"]
    file: str | None = None
    posting: PostingResult | None = None


class ClipError(Strict):
    error: str


class Health(Strict):
    ok: Literal[True]
    protocol: Literal[1]
    inbox: int                     # number of .json files in clips/inbox/


class ClipOutcome(Strict):
    clip: str                      # clips/<folder>/<name>.json, where the clip ended up
    posting: PostingResult


class ParseSummary(Strict):
    results: list[ClipOutcome]


class StoredClip(Strict):
    format: Literal[1]
    key: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
    received_at: AwareDatetime
    clip: Clip


def posting_key(url: str) -> str:
    """First 16 hex characters of SHA-1 of the canonical URL.

    Canonical URL: no #fragment, no utm_* query parameters (rest kept in order), no trailing
    "/", then no trailing "/application" or "/apply". Same result as v0's `serve.clip_key`,
    so the keys of stored v0 clips stay valid.
    """
    base, _, query = url.split("#", 1)[0].partition("?")
    base = re.sub(r"/(application|apply)/?$", "", base.rstrip("/"))
    kept = [p for p in query.split("&") if p and not p.lower().startswith("utm_")]
    canon = base + ("?" + "&".join(kept) if kept else "")
    return hashlib.sha1(canon.encode("utf-8")).hexdigest()[:16]
