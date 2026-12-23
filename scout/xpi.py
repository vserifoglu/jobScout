"""Pack `extension/` into an unsigned .xpi (`make sign` gets it signed)."""

import json
import zipfile
from pathlib import Path

from scout import paths


def files() -> list[Path]:
    """manifest, html, js, svg, LICENSE and protocol/ schemas; no Markdown files and no tests."""
    root = paths.EXTENSION
    found = [p for p in root.iterdir() if p.is_file() and (p.suffix in (".json", ".html", ".js", ".svg") or p.name == "LICENSE")]
    found += [p for p in (root / "protocol").glob("*") if p.is_file()] if (root / "protocol").is_dir() else []
    return sorted(found, key=lambda p: p.relative_to(root).as_posix())


def build() -> Path:
    version = json.loads(paths.MANIFEST.read_text(encoding="utf-8"))["version"]
    paths.DIST.mkdir(parents=True, exist_ok=True)
    target = paths.DIST / f"scout-clipper-{version}.xpi"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files():
            z.write(p, p.relative_to(paths.EXTENSION).as_posix())
    return target
