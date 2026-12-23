"""The job-site list (`sites/job-sites.txt`), the ban list (`sites/banned-sites.txt`) and the
names of single-company sites (`sites/company-sites.txt`).

The first two hold one host, or host/path, per line, the third `<host> = <company name>`; empty
lines and lines starting with `#` are skipped. They are read fresh on every call, so an edit applies at once, without a
restart. The ban wins over the list: a banned site is never on the list.
"""

import urllib.parse

from scout import paths


def _entries(path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        entry = line.strip().lower()
        if entry and not entry.startswith("#"):
            out.append(entry)
    return out


def _split(entry: str) -> tuple[str, str]:
    """`xing.com/jobs` -> (`xing.com`, `jobs`); `jobs.lever.co` -> (`jobs.lever.co`, ``)."""
    host, _, path = entry.partition("/")
    return host, path.strip("/")


def _host_banned(host: str, bans: list[str]) -> bool:
    return any(host == b or host.endswith("." + b) for b in bans)


def banned() -> list[str]:
    """The entries of the ban list; a missing file means no bans."""
    return _entries(paths.BANNED)


def is_banned(host: str) -> bool:
    """True if `host` equals a banned entry or is a subdomain of one."""
    return _host_banned(host.lower(), banned())


def load() -> list[str]:
    """The entries of the site list, minus banned ones. A missing list means no sites."""
    bans = banned()
    return [e for e in _entries(paths.SITES) if not _host_banned(_split(e)[0], bans)]


def on_list(url: str) -> bool:
    """True if `url` is http(s), its host isn't banned, and it matches an entry of the list.

    A host matches an entry's host when it equals it or is a subdomain of it; an entry with
    a path (`xing.com/jobs`) also needs the URL path to start with `/jobs`.
    """
    try:
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").lower()
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not host or is_banned(host):
        return False
    for entry in load():
        site, path = _split(entry)
        if (host == site or host.endswith("." + site)) and (not path or u.path.startswith("/" + path)):
            return True
    return False


def company_name(host: str) -> str | None:
    """The company `sites/company-sites.txt` names for `host` or a domain above it, or None.

    The most specific host wins. Lines without a host and a name are skipped.
    """
    try:
        text = paths.COMPANY_SITES.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    names = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        site, _, name = (part.strip() for part in line.partition("="))
        if site and name:
            names[site.lower()] = name
    found = [site for site in names if host == site or host.endswith("." + site)]
    return names[max(found, key=len)] if found else None
