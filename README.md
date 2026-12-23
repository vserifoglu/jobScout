# scout

Open a job posting in Firefox, click a button, and scout saves it as a Markdown file on your computer.

## What you need
- Linux with systemd (WSL works too)
- Firefox 140 or newer
- Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) and `make`

## Set it up
1. In the scout folder (no spaces in its path), run:
   ```
   make install-service
   ```
2. In Firefox, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on…** and choose `extension/manifest.json`.
3. Open a job posting and click scout's button. It is in the toolbar or behind the puzzle-piece icon.

Your file is in `job-postings/<company>/<title>/job-description.md`.

Scout starts by itself when you log in. Firefox forgets the add-on when it restarts, so repeat step 2 then.

## Make it yours
- **Add a site:** scout saves only from the sites in `sites/job-sites.txt`. Add yours on its own line.
- **Save somewhere else:** change `output.dir` in `config.json`.

## If it doesn't work
- `make status` shows whether scout is running.
- `make restart` restarts it.
- `make logs` shows what went wrong.

[Add-on](extension/README.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Commit rules](COMMIT-RULES.md) · [MIT licence](LICENSE)
