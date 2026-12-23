# Commit rules

- One commit is one change, with its tests and docs.
- Message: `<area>: <what changed>`, then a line `Why: <reason>`. The area is the part you changed, such as `add-on`, `server`, `parser` or `docs`.
- If users will notice the change, add it to `CHANGELOG.md`. For the add-on, use `extension/CHANGELOG.md` and raise `version` in `extension/manifest.json`.
- `make test` must pass.
- Never commit your settings, saved pages, postings or tokens.
- No `Co-Authored-By` or other AI context related lines.
