# What the add-on and the server send each other

This page describes protocol version 1. The rules are enforced by code, not by this page:

- `scout/protocol.py` is the source of truth. The server checks every request against it and refuses what doesn't fit.
- `protocol/*.schema.json` is the same contract as JSON Schema. `scout schema` generates it, and the tests fail if it is out of date or if the add-on sends something else.

## Sending a page

`POST http://localhost:<port>/clip` with the headers `Content-Type: application/json` and `X-Scout: clip`. The port is 8765 unless you set another one in both places: the add-on's options page and scout's `config.json`.

The body is one JSON object, a "clip", of at most 8,000,000 bytes. Every field is required, and an unknown field is refused.

| Field | What it holds | Limit |
|---|---|---|
| `protocol` | always `1` | |
| `url` | the page's address, `http` or `https` | 4,000 characters |
| `page_title` | the tab's title | 2,000 characters |
| `referrer` | the page you came from, or `""` | 4,000 characters |
| `trigger` | `"button"` (`"auto"` only in clips from old versions) | |
| `captured_at` | the time of the click, ISO 8601 with a time zone | |
| `job_postings` | the page's schema.org `JobPosting` data, unchanged | 20 items |
| `page_text` | the page's visible text | 1,500,000 characters |

The add-on cuts the title, the referrer, the list and the text to these limits before sending.

## The answer

| HTTP | Body | Meaning |
|---|---|---|
| 200 | `{"status": "saved", "file": "…", "posting": {…}}` | the page was saved; `posting` says what became of it |
| 200 | `{"status": "duplicate", …}` | this posting was saved before |
| 200 | `{"status": "not-listed", …}` | the site is not on the list, or is banned; nothing was saved |
| 400, 413, 422 | `{"error": "…"}` | not JSON, too large, or not a valid clip |
| 403 | `{"error": "…"}` | wrong path, host or origin, or the `X-Scout` header is missing |
| 500 | `{"error": "…"}` | the server failed |

### `posting`

The page is saved first and read afterwards, so a failure here never loses it.

| `outcome` | Meaning |
|---|---|
| `written` | the posting file was written: `path`, `title`, `company` and `flags` are set |
| `already` | there is a file for this posting already, at `path` |
| `rejected` | no file was written; `reason` says why |
| `error` | the program that reads the page crashed; `reason` says where |

## Who may send

- The server listens on this computer only and accepts only the `Host` values `localhost:<port>` and `127.0.0.1:<port>`.
- `Origin` must be missing, scout's own page, or a Firefox add-on (`moz-extension://…`).
- A web page can't set the `X-Scout` header without asking the server first, and the server never agrees. So a web page can't send clips.

`GET /health` answers `{"ok": true, "protocol": 1, "inbox": <number of clips waiting>}`.

## Changing it

Change `scout/protocol.py`, run `scout schema`, update this page, and raise `version` in `manifest.json`. A change that an old add-on or a saved clip can't satisfy needs a new protocol number.
