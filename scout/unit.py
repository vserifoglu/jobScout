"""Write the systemd unit file: `python -I -m scout.unit <scout folder> <unit file>`.

`make install-service` runs it. The unit is `deploy/scout.service.in` with `@ROOT@` filled in,
plus an `Environment=` line when `SCOUT_HOME` is set.
"""

import os
import sys
from pathlib import Path

from scout import paths


def environment_line(folder: str) -> str:
    """`Environment="SCOUT_HOME=…"`, escaped for systemd: quotes, backslashes and `%` specifiers."""
    if any(ord(c) < 32 or ord(c) == 127 or "\ud800" <= c <= "\udfff" for c in folder):
        raise SystemExit(f"scout: SCOUT_HOME can't go into the unit file (control or non-UTF-8 characters): {folder!r}")
    escaped = folder.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'Environment="SCOUT_HOME={escaped}"'


def unit_text(root: str) -> str:
    text = (paths.ROOT / "deploy" / "scout.service.in").read_bytes().decode("utf-8")
    text = text.replace("@ROOT@", root)
    if os.environ.get("SCOUT_HOME"):
        text = text.replace("[Service]\n", f"[Service]\n{environment_line(str(paths.DATA))}\n")
    return text


def main(argv: list[str]) -> None:
    root, target = argv
    content = unit_text(root).encode("utf-8")  # all checks pass before the old file is touched
    Path(target).write_bytes(content)


if __name__ == "__main__":
    main(sys.argv[1:])
