"""`scout status`.

Nothing here raises for a missing file or a down server: `status` reports what it can.
"""

import json
import subprocess
import urllib.request
from pathlib import Path

from scout import config, paths, protocol
from scout.config import ConfigError


def addon_version() -> str:
    try:
        return json.loads(paths.MANIFEST.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def _port() -> int:
    """The server's port from config.json; a broken config must not stop status, so the default."""
    try:
        return config.server_port()
    except ConfigError:
        return paths.PORT


def _server_line() -> str:
    url = f"http://localhost:{_port()}/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            health = protocol.Health.model_validate_json(resp.read())
        return f"up (protocol {health.protocol})"
    except Exception:
        return "down"


def _service_line() -> str:
    try:
        out = subprocess.run(
            ["systemctl", "--user", "is-active", "scout.service"],
            capture_output=True, text=True, timeout=5,
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown (systemctl not available)"


def _count(folder: Path, pattern: str = "*.json") -> int:
    return sum(1 for _ in folder.glob(pattern)) if folder.is_dir() else 0


def _newest(folder: Path, pattern: str = "*.json") -> Path | None:
    files = sorted(folder.glob(pattern)) if folder.is_dir() else []
    return files[-1] if files else None


def _newest_clip_line() -> str:
    best = None
    for folder in (paths.INBOX, paths.DONE, paths.REJECTED):
        f = _newest(folder)
        if f and (best is None or f.name > best.name):
            best = f
    if best is None:
        return "none"
    try:
        stored = protocol.StoredClip.model_validate_json(best.read_bytes())
        return f"{best.name}, received {stored.received_at.isoformat()}, {stored.clip.url}"
    except Exception:
        return f"{best.name} (unreadable)"


def _newest_rejected_line() -> str:
    f = _newest(paths.REJECTED)
    if f is None:
        return "none"
    reason = f.with_name(f.name[: -len(".json")] + ".reason.txt")
    try:
        text = reason.read_text(encoding="utf-8").strip().splitlines()
        return f"{f.name}: {text[0] if text else '(no reason)'}"
    except OSError:
        return f"{f.name}: (no reason file)"


def _postings_line() -> str:
    """`<n> waiting in <output folder>`: the ready files the consumer hasn't taken yet."""
    try:
        out = config.output_dir()
    except ConfigError as err:
        return f"unknown ({' '.join(err.message.split())})"
    try:
        n = sum(1 for _ in out.glob(f"*/*/{paths.OUTPUT_NAME}")) if out.is_dir() else 0
    except OSError:  # a folder vanished while it was listed
        n = 0
    return f"{n} waiting in {out}"


def lines() -> list[str]:
    return [
        f"server:         {_server_line()}",
        f"service:        {_service_line()}",
        f"clips:          inbox {_count(paths.INBOX)}, done {_count(paths.DONE)}, rejected {_count(paths.REJECTED)}, filtered {_count(paths.FILTERED)}",
        f"newest clip:    {_newest_clip_line()}",
        f"newest reject:  {_newest_rejected_line()}",
        f"postings:       {_postings_line()}",
        f"add-on version: {addon_version()}",
    ]
