"""Copy the example settings into the data folder: `python -I -m scout.setup`.

`make setup` runs it after `uv sync`. Each file of `examples/` that is missing in `paths.DATA`
(`config.json`, `sites/*.txt`) is copied there. A file that exists is never touched. Prints one line per
file copied, and nothing else.
"""

from pathlib import Path

from scout import paths

FILES = ("config.json", "sites/job-sites.txt", "sites/banned-sites.txt", "sites/company-sites.txt")


def copy_missing(data: Path, examples: Path) -> list[Path]:
    """Copy each file of FILES that is not in `data`; return the paths written."""
    copied = []
    for name in FILES:
        target = data / name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(target, "xb") as out:  # "x": never overwrites, even if a file appears meanwhile
                out.write((examples / name).read_bytes())
        except FileExistsError:
            continue
        copied.append(target)
    return copied


def main() -> None:
    for target in copy_missing(paths.DATA, paths.EXAMPLES):
        print(f"copied {target}")


if __name__ == "__main__":
    main()
