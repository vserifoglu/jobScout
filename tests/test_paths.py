"""The site lists live in sites/, and companies/ holds only postings."""

import subprocess

from scout import paths


def test_lists_are_in_sites_folder():
    assert paths.SITES == paths.DATA / "sites" / "job-sites.txt"
    assert paths.BANNED == paths.DATA / "sites" / "banned-sites.txt"
    assert (paths.EXAMPLES / "sites" / "job-sites.txt").is_file()  # what `make setup` copies
    assert (paths.EXAMPLES / "sites" / "banned-sites.txt").is_file()


def test_git_tracks_no_file_in_companies():
    # Asks git, never scans the real companies/ folder (it holds real postings).
    out = subprocess.run(
        ["git", "ls-files", "companies/"], cwd=paths.ROOT, capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == ""
