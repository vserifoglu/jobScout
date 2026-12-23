"""Convert a stored v0 clip (written by `serve.py`) into a v1 `StoredClip`.

v0 is what clips looked like before protocol 1. Pure: no file access.
The clip content stays untrusted data; it is only moved between fields, never interpreted.
"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from scout.protocol import MAX_PAGE_TEXT, PROTOCOL_VERSION, STORED_FORMAT, StoredClip, posting_key

BERLIN = ZoneInfo("Europe/Berlin")

# The same cuts the add-on makes before sending (`extension/PROTOCOL.md`).
MAX_PAGE_TITLE = 2000
MAX_REFERRER = 4000
MAX_JOB_POSTINGS = 20


def _cut(value, limit):
    """Cut strings and lists to `limit`; leave anything else for validation to refuse."""
    return value[:limit] if isinstance(value, (str, list)) else value


def from_v0(raw: bytes) -> StoredClip:
    """Raw bytes of a v0 clip file -> `StoredClip`.

    Raises `ValueError` (or its subclass `pydantic.ValidationError`) if the bytes are not
    a JSON object or don't make a valid v1 clip.
    """
    v0 = json.loads(raw)
    if not isinstance(v0, dict):
        raise ValueError("v0 clip is not a JSON object")
    url = v0.get("url")
    if not isinstance(url, str):
        raise ValueError("v0 clip has no url")
    clipped = v0.get("clipped")
    if not isinstance(clipped, str):
        raise ValueError("v0 clip has no clipped time")
    when = datetime.fromisoformat(clipped)
    if when.tzinfo is None:
        when = when.replace(tzinfo=BERLIN)
    stamp = when.isoformat()
    stored = {
        "format": STORED_FORMAT,
        "key": posting_key(url),
        "received_at": stamp,
        "clip": {
            "protocol": PROTOCOL_VERSION,
            "url": url,
            "page_title": _cut(v0.get("title"), MAX_PAGE_TITLE),
            "referrer": _cut(v0.get("referrer"), MAX_REFERRER),
            "trigger": "button" if v0.get("manual") is True else "auto",
            "captured_at": stamp,
            "job_postings": _cut(v0.get("jobPosting"), MAX_JOB_POSTINGS),
            "page_text": _cut(v0.get("text"), MAX_PAGE_TEXT),
        },
    }
    return StoredClip.model_validate_json(json.dumps(stored, ensure_ascii=False))
