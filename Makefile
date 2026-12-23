ROOT := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
SCOUT = $(ROOT)/.venv/bin/python -I -m scout

# A bare `make` must never parse; `help` is the default target.
.DEFAULT_GOAL := help

.PHONY: parse
parse: ## turn every clip in clips/inbox/ into <output.dir>/<company>/<title>/job-description.md
	$(SCOUT) parse

ARGS ?= list
.PHONY: retry
retry: ## list rejected clips that would pass now; ARGS="last 3", ARGS=all or ARGS="clip <name>" retries them
	$(SCOUT) retry $(ARGS)

UNIT := $(HOME)/.config/systemd/user/scout.service
SERVICE ?= scout.service

# The server's port: PORT= on the command line wins, else server.port in config.json, else 8765.
# Lazy (?=): only the targets that use PORT read the config. A broken config leaves it empty,
# and check-live then fails with the reason (PORT_CMD prints it on stderr).
PORT_CMD = $(ROOT)/.venv/bin/python -I -m scout.config
PORT ?= $(shell $(PORT_CMD) 2>/dev/null)

.PHONY: help setup test install-service uninstall-service start stop restart logs status check-live xpi

help: ## list the targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

setup: ## install dependencies (uv sync); copy the example settings that are missing
	uv sync
	$(ROOT)/.venv/bin/python -I -m scout.setup

test: ## run the tests (Python and the add-on's, which need Node), then check the schemas
	uv run pytest
	$(SCOUT) schema --check
	@command -v node >/dev/null || { echo "FAIL Node is missing: the add-on's tests (extension/tests/) need it. Install Node, then run make test again." >&2; exit 1; }
	node --test extension/tests/*.test.js

install-service: setup write-unit ## install and start scout.service
	systemctl --user daemon-reload
	systemctl --user enable --now scout.service

.PHONY: write-unit
write-unit:  # only the unit file, no systemctl; SCOUT_HOME goes into it when set
	mkdir -p $(dir $(UNIT))
	$(ROOT)/.venv/bin/python -I -m scout.unit "$(ROOT)" "$(UNIT)"

uninstall-service: ## stop scout.service and remove its unit file
	-systemctl --user disable --now scout.service
	rm -f $(UNIT)
	systemctl --user daemon-reload

start: ## start scout.service
	systemctl --user start scout.service

stop: ## stop scout.service
	systemctl --user stop scout.service

restart: ## restart scout.service
	systemctl --user restart scout.service

logs: ## follow the last 50 lines of the service log
	journalctl --user -u scout.service -n 50 -f

status: ## show server, clips, postings state
	$(SCOUT) status

# check-live sends every request to 127.0.0.1 with the Host header the server expects, and
# each one gives up after 10 s, so a hung server fails instead of hanging.
CURL = curl -sf --max-time 10 -H 'Host: localhost:$(PORT)'
URL = http://127.0.0.1:$(PORT)
# Optional: scout comes without a search page. If there is one, the server must serve it unchanged.
SEARCH_PAGE = $(or $(SCOUT_HOME),$(ROOT))/searches.html

# Reads the saved /progress body (argv[1]); argv[2:] are the keys it must have. Prints one
# "ok" line with the counts and the sha256 of the body, or prints nothing and exits 1.
define PROGRESS_PY
import hashlib, json, sys
try:
    body = open(sys.argv[1], "rb").read()
    data = json.loads(body)
    if not isinstance(data, dict) or any(k not in data for k in sys.argv[2:]):
        sys.exit(1)
    size = lambda v: len(v) if isinstance(v, (list, dict)) else json.dumps(v)
    print("ok   GET /progress: runs=%s removed=%s cadence=%s cadenceAt=%s sha256=%s" % (
        size(data["runs"]), size(data["removed"]), json.dumps(data["cadence"]),
        json.dumps(data["cadenceAt"]), hashlib.sha256(body).hexdigest()))
except Exception:
    sys.exit(1)
endef
export PROGRESS_PY

# Each check keeps its command's output first and tests that command's own exit status, so
# a tool that fails (no user bus, no journal, no answer) is a FAIL, never an "ok".
check-live: ## check the running service: active, page, progress, health, journal (exit 1 on any failure)
	@[ -n "$(PORT)" ] || { $(PORT_CMD) >/dev/null; exit 1; }
	@fail=0; tmp=$$(mktemp -d) || exit 1; \
	trap 'rm -f "$$tmp/page" "$$tmp/progress" "$$tmp/health"; rmdir "$$tmp"' EXIT; \
	if state=$$(systemctl --user is-active $(SERVICE)) && [ "$$state" = active ]; then echo "ok   $(SERVICE) is active"; \
	else echo "FAIL $(SERVICE) is $${state:-unknown (systemctl gave no answer)}"; fail=1; fi; \
	if [ ! -e $(SEARCH_PAGE) ]; then echo "skip GET /: there is no searches.html"; \
	elif ! $(CURL) -o "$$tmp/page" $(URL)/; then echo "FAIL GET / did not answer"; fail=1; \
	elif ! cmp -s "$$tmp/page" $(SEARCH_PAGE); then echo "FAIL GET / differs from searches.html"; fail=1; \
	else echo "ok   GET / equals searches.html, sha256=$$(sha256sum < "$$tmp/page" | cut -d' ' -f1)"; fi; \
	if ! $(CURL) -o "$$tmp/progress" $(URL)/progress; then echo "FAIL GET /progress did not answer"; fail=1; \
	elif ! python3 -I -c "$$PROGRESS_PY" "$$tmp/progress" "runs" "removed" "cadence" "cadenceAt" 2>/dev/null; then \
	  echo "FAIL GET /progress is not a JSON object with runs, removed, cadence, cadenceAt"; fail=1; fi; \
	if ! $(CURL) -o "$$tmp/health" $(URL)/health; then echo "FAIL GET /health did not answer"; fail=1; \
	elif ! python3 -I -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("ok") is True else 1)' "$$tmp/health" 2>/dev/null; then \
	  echo "FAIL GET /health is not \"ok\": true"; fail=1; \
	else echo "ok   GET /health \"ok\": true"; fi; \
	if ! journal=$$(journalctl --user -u $(SERVICE) -n 30 --no-pager); then echo "FAIL cannot read the journal of $(SERVICE)"; fail=1; \
	elif printf '%s\n' "$$journal" | grep -q Traceback; then echo "FAIL the last 30 journal lines have a Traceback"; fail=1; \
	else echo "ok   no Traceback in the last 30 journal lines"; fi; \
	exit $$fail

xpi: ## pack the add-on into dist/ (unsigned)
	$(SCOUT) xpi

# A signed add-on stays installed. Signing uploads the packed files to Mozilla (unlisted: not in
# the store), so it happens only when you type it. The key comes from the environment; it is
# never printed or passed as an argument.
WEB_EXT := npx --yes web-ext@10.10.0
.PHONY: sign
sign: ## UPLOAD the add-on to Mozilla for signing (unlisted); needs AMO_JWT_ISSUER and AMO_JWT_SECRET
	@[ -n "$$AMO_JWT_ISSUER" ] && [ -n "$$AMO_JWT_SECRET" ] || { echo "FAIL set AMO_JWT_ISSUER and AMO_JWT_SECRET first (the API key from addons.mozilla.org, Developer Hub)" >&2; exit 1; }
	@src=$$(mktemp -d) && \
	xpi=$$($(ROOT)/.venv/bin/python -I -c 'from scout import xpi; print(xpi.build())') && \
	$(ROOT)/.venv/bin/python -I -m zipfile -e "$$xpi" "$$src" && \
	WEB_EXT_API_KEY="$$AMO_JWT_ISSUER" WEB_EXT_API_SECRET="$$AMO_JWT_SECRET" \
	$(WEB_EXT) sign --channel=unlisted --source-dir "$$src" --artifacts-dir $(ROOT)/dist --no-config-discovery
