"""The model pass of the filter: one question to Claude Haiku through `claude -p`.

A posting is untrusted text, so the call is boxed in:
- **No tools, no MCP, no skills, no settings, no session file** (`--tools ""`, `--strict-mcp-config`,
  `--disable-slash-commands`, `--setting-sources ""`, `--no-session-persistence`). The model can only
  answer; there is nothing a hostile posting could make it do.
- It runs in an empty temporary folder, so no `CLAUDE.md`, hooks or project files are in reach.
- Its environment is `PATH`, `HOME`, `LANG` and the one token, nothing else of ours.
- The answer is forced into a JSON schema (`--json-schema`) and then validated again, strictly, by
  pydantic: only fixed words and short strings get through.
- A per-call budget and a timeout. Any failure raises `LlmError`; the caller decides what that means.

The token is `CLAUDE_CODE_OAUTH_TOKEN` in the file named by `filter.model.env_file` (scout keeps no copy and the file must be `chmod 600`). It is never logged or printed, and no error
message contains the token or the posting.
"""

import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

TOKEN_NAME = "CLAUDE_CODE_OAUTH_TOKEN"


class LlmError(Exception):
    """The model pass failed. The message is safe to log: it never holds posting text."""


def read_token(env_file: Path | str) -> str:
    """`CLAUDE_CODE_OAUTH_TOKEN` from the file. `~` is expanded. Refuses a file other users can read."""
    path = Path(env_file).expanduser()
    try:
        info = path.stat()
    except OSError:
        raise LlmError(f"can't find the token file {path}") from None
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise LlmError(f"{path.name} is readable by other users: run chmod 600 {path.name}")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        raise LlmError(f"can't read {path.name}") from None
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        if sep and name.strip() == TOKEN_NAME:
            token = value.strip().strip("'\"")
            if token:
                return token
    raise LlmError(f"{path.name} has no {TOKEN_NAME}")


def ask(
    system: str,
    prompt: str,
    schema: dict[str, Any],
    *,
    model: str,
    timeout: int,
    budget_usd: float,
    token: str | None,
) -> dict[str, Any]:
    """Run one prompt and return the schema-shaped answer. Raises `LlmError` on any failure.

    `token=None` leaves the token out and lets `claude` use its own login (for manual tries only;
    the filter always passes the token from `filter.model.env_file`).
    """
    command = [
        "claude", "-p",
        "--model", model,
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--setting-sources", "",
        "--no-session-persistence",
        "--max-budget-usd", str(budget_usd),
        "--output-format", "json",
        "--system-prompt", system,
        "--json-schema", json.dumps(schema),
    ]
    env = {name: os.environ[name] for name in ("PATH", "HOME", "LANG") if name in os.environ}
    if token is not None:
        env[TOKEN_NAME] = token
    with tempfile.TemporaryDirectory(prefix="scout-llm-") as empty:
        try:
            done = subprocess.run(
                command, input=prompt, capture_output=True, text=True,
                timeout=timeout, cwd=empty, env=env, check=False,
            )
        except subprocess.TimeoutExpired:
            raise LlmError(f"the model didn't answer in {timeout}s") from None
        except OSError as err:
            raise LlmError(f"can't run claude: {err.strerror or err}") from None
    try:
        out = json.loads(done.stdout)
    except ValueError:
        raise LlmError(f"claude exited {done.returncode} without JSON output") from None
    if not isinstance(out, dict) or out.get("is_error") or done.returncode != 0:
        subtype = out.get("subtype") if isinstance(out, dict) else None
        raise LlmError(f"claude failed (exit {done.returncode}, {subtype or 'no detail'})")
    answer = out.get("structured_output")
    if not isinstance(answer, dict):
        raise LlmError("claude gave no structured answer")
    return answer
