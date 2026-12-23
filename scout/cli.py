"""`python -m scout <command>`.

Each command is one `add_parser` block in `build_parser()` plus one handler function,
so a new command is added without touching the others.
"""

import argparse
import json
import sys

from scout import paths, protocol

# extension/protocol/<file> -> the model it's generated from.
SCHEMAS = {
    "clip.schema.json": protocol.Clip,
    "clip-result.schema.json": protocol.ClipResult,
    "clip-error.schema.json": protocol.ClipError,
    "stored-clip.schema.json": protocol.StoredClip,
    "health.schema.json": protocol.Health,
}


def schema_text(model) -> str:
    return json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"


def cmd_schema(args) -> int:
    """Write extension/protocol/*.schema.json; with --check, only report the files that differ."""
    folder = paths.PROTOCOL_SCHEMAS
    if args.check:
        differ = []
        for name, model in SCHEMAS.items():
            path = folder / name
            try:
                current = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                current = None
            if current != schema_text(model):
                differ.append(path)
        for path in differ:
            print(f"differs: {path}")
        return 1 if differ else 0
    folder.mkdir(parents=True, exist_ok=True)
    for name, model in SCHEMAS.items():
        (folder / name).write_text(schema_text(model), encoding="utf-8")
    return 0


def cmd_parse(args) -> int:
    """Parse every clip in clips/inbox/; exit 1 if any clip ended in an internal error."""
    # Imported here, not at the top: `scout serve` goes through this module, and a broken
    # parser module must not stop the server.
    from scout import parse, pipeline

    code = parse.print_summary(pipeline.run_inbox(dry_run=args.dry_run))
    if args.dry_run:
        print("dry run: nothing was written or moved")
    return code


def cmd_retry(args) -> int:
    """`scout retry <child>`: the child's `pick` chooses the clips, everything else is shared."""
    from scout import parse, retry

    try:
        postings = args.pick(retry, args)
    except retry.UnknownClip as err:
        print(err, file=sys.stderr)
        return 1
    if args.preview:
        return retry.print_preview(retry.preview(postings))
    print(f"retrying {sum(map(len, postings))} clips of {len(postings)} postings", flush=True)
    return parse.print_summary(retry.run(postings))


def positive(text: str) -> int:
    """An argparse type: a whole number, 1 or more."""
    number = int(text) if text.isascii() and text.isdigit() else 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of 1 or more")
    return number


def add_retry(sub) -> None:
    """`scout retry` and its children. A new child is one `add_parser` block with a `pick`:
    a function of (the `scout.retry` module, args) that returns the postings to retry."""
    retry = sub.add_parser("retry", help="run rejected clips through the parser again")
    children = retry.add_subparsers(dest="which", required=True)
    retry.set_defaults(handler=cmd_retry, preview=False)

    p = children.add_parser("list", help="show what would pass now; change nothing")
    p.set_defaults(pick=lambda retry, args: retry.everything(), preview=True)

    p = children.add_parser("last", help="retry the newest rejected postings, e.g. last 3")
    p.add_argument("count", type=positive, help="how many postings")
    p.set_defaults(pick=lambda retry, args: retry.last(args.count))

    p = children.add_parser("all", help="retry every rejected posting")
    p.set_defaults(pick=lambda retry, args: retry.everything())

    p = children.add_parser("clip", help="retry one clip, by its name from the list")
    p.add_argument("name", help="the clip's file name, with or without .json")
    p.set_defaults(pick=lambda retry, args: retry.named(args.name))


def cmd_serve(args) -> int:
    """Run the server on 127.0.0.1 (search page, progress, clips, health).

    The port is `--port`, else `server.port` in config.json. A broken config is
    one warning line and the default port, so the search page and saving clips keep working.
    """
    from scout import config, server

    port = args.port
    if port is None:
        try:
            port = config.server_port()
        except config.ConfigError as err:
            port = paths.PORT
            print(f"scout serve: using port {port}: {' '.join(err.message.split())}", file=sys.stderr)
    server.serve(port)
    return 0


class MigrateError(Exception):
    """One clip file couldn't be migrated; the message is the line to print."""


def migrate_file(path) -> str:
    """Convert one clip file to a v1 `StoredClip` in place; return the line to print.

    Already valid as `StoredClip` -> skipped. Otherwise `migrate.from_v0`, written atomically
    (`.tmp`, then `os.replace`); if the key changed, the file gets the new key in its name.
    The clip content is untrusted data: it is moved between fields, never interpreted.
    """
    import os
    import re

    from pydantic import ValidationError

    from scout import migrate

    rel = path.relative_to(paths.CLIPS.parent).as_posix()
    raw = path.read_bytes()
    try:
        protocol.StoredClip.model_validate_json(raw)
        return f"skipped: {rel} (already v1)"
    except ValidationError:
        pass
    try:
        stored = migrate.from_v0(raw)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "(top level)"
        raise MigrateError(f"failed: {rel}: {where}: {first['msg']}") from e
    except ValueError as e:
        raise MigrateError(f"failed: {rel}: {e}") from e
    m = re.match(r"^(?P<stamp>.+)-[0-9a-f]{16}\.json$", path.name)
    stamp = m["stamp"] if m else stored.received_at.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{stamp}-{stored.key}.json")
    if target != path and target.exists():
        raise MigrateError(f"failed: {rel}: {target.name} exists already")
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(stored.model_dump_json(indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    if target == path:
        return f"migrated: {rel}"
    path.unlink()
    return f"migrated: {rel} -> {target.relative_to(paths.CLIPS.parent).as_posix()}"


def cmd_migrate_clips(args) -> int:
    """Convert every v0 clip in clips/inbox/ and clips/done/ to v1; one line per file."""
    failed = 0
    for folder in (paths.INBOX, paths.DONE):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            try:
                print(migrate_file(path))
            except MigrateError as e:
                failed += 1
                print(e)
    return 1 if failed else 0


def cmd_status(args) -> int:
    from scout import status

    print("\n".join(status.lines()))
    return 0


def cmd_xpi(args) -> int:
    from scout import xpi

    print(f"wrote {xpi.build()} (unsigned)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout", description="Save the job postings you open.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("schema", help="write the add-on's JSON Schema files from the pydantic models")
    p.add_argument("--check", action="store_true", help="write nothing; exit 1 if a file differs")
    p.set_defaults(handler=cmd_schema)

    p = sub.add_parser("parse", help="turn every clip in clips/inbox/ into <output.dir>/<company>/<title>/job-description.md")
    p.add_argument("--dry-run", action="store_true", help="only show what would happen; write and move nothing")
    p.set_defaults(handler=cmd_parse)

    add_retry(sub)

    p = sub.add_parser("serve", help="run the server on 127.0.0.1 (search page, progress, clips)")
    p.add_argument("--port", type=int, default=None, help=f"port to listen on (default: server.port in config.json, else {paths.PORT})")
    p.set_defaults(handler=cmd_serve)

    p = sub.add_parser("migrate-clips", help="convert v0 clips in clips/inbox/ and clips/done/ to v1")
    p.set_defaults(handler=cmd_migrate_clips)

    p = sub.add_parser("status", help="show the server, clips and postings state")
    p.set_defaults(handler=cmd_status)

    p = sub.add_parser("xpi", help="pack extension/ into dist/scout-clipper-<version>.xpi (unsigned)")
    p.set_defaults(handler=cmd_xpi)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
