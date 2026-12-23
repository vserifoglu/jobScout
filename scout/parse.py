"""`scout parse`: print what `pipeline.run_inbox` did, one line per clip, then a summary.

```
written   job-postings/nimbulon/senior-applied-ai-engineer/job-description.md   (flags: none)
already   job-postings/nimbulon/senior-applied-ai-engineer/job-description.md
rejected  20261201-223435-1e06e9ee62e004b8.json   no company name: …
---
3 clips: 1 written, 1 already written, 1 rejected, 0 errors
```
"""

from pathlib import PurePosixPath

from scout.protocol import ParseSummary

GAP = "   "


def print_summary(summary: ParseSummary) -> int:
    """Print the lines; return the exit code: 1 if any outcome is `error`, else 0.

    Rejects are normal, not errors.
    """
    results = summary.results
    path_width = max((len(r.posting.path or "") for r in results if r.posting.outcome == "written"), default=0)
    refused = [r for r in results if r.posting.outcome in ("rejected", "error")]
    name_width = max((len(PurePosixPath(r.clip).name) for r in refused), default=0)
    counts = {"written": 0, "already": 0, "rejected": 0, "error": 0}
    for r in results:
        p = r.posting
        counts[p.outcome] += 1
        if p.outcome == "written":
            flags = ", ".join(p.flags) or "none"
            print(f"{'written':<10}{p.path:<{path_width}}{GAP}(flags: {flags})")
        elif p.outcome == "already":
            print(f"{'already':<10}{p.path or PurePosixPath(r.clip).name + GAP + 'delivered before'}")
        else:
            print(f"{p.outcome:<10}{PurePosixPath(r.clip).name:<{name_width}}{GAP}{p.reason}")
    print("---")
    print(
        f"{len(results)} clips: {counts['written']} written, {counts['already']} already written, "
        f"{counts['rejected']} rejected, {counts['error']} errors"
    )
    return 1 if counts["error"] else 0
