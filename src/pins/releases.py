"""Where releases come from: PyPI, GitHub, Ansible Galaxy, and the Pythons uv can install. Pre-releases and yanked releases
don't count."""

import json
import os
import subprocess
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

Fetch = Callable[[str], bytes]
Run = Callable[[list[str]], str]

GALAXY = "https://galaxy.ansible.com"


@dataclass(frozen=True)
class Release:
    version: Version
    date: datetime | None   # when it came out; None if unknown
    name: str   # the tag or version text as published


def http_fetch(url: str) -> bytes:
    headers = {"User-Agent": "bootstrap-outdated"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and url.startswith("https://api.github.com/"):   # optional: a higher rate limit
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        return response.read()


def run_command(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout


def _stable(text: str) -> Version | None:
    try:
        version = Version(text.removeprefix("v"))
    except InvalidVersion:
        return None
    return None if version.is_prerelease or version.is_devrelease else version


def pypi(project: str, fetch: Fetch) -> list[Release]:
    """The project's stable releases."""
    data = json.loads(fetch(f"https://pypi.org/pypi/{project}/json"))
    releases = []
    for text, files in data["releases"].items():
        files = [f for f in files if not f["yanked"]]
        if files and (version := _stable(text)):
            releases.append(Release(version, min(datetime.fromisoformat(f["upload_time_iso_8601"]) for f in files), text))
    return releases


def github(repo: str, fetch: Fetch) -> list[Release]:
    """The repository's published releases, without drafts, pre-releases and tags that aren't versions."""
    data = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=100"))
    return [Release(version, datetime.fromisoformat(r["published_at"]), r["tag_name"])
            for r in data if not r["draft"] and not r["prerelease"] and (version := _stable(r["tag_name"]))]


def galaxy(name: str, fetch: Fetch) -> list[tuple[Release, SpecifierSet]]:
    """A collection's stable releases on Ansible Galaxy, each with the ansible-core versions it runs on."""
    namespace, collection = name.split(".")
    url = f"{GALAXY}/api/v3/plugin/ansible/content/published/collections/index/{namespace}/{collection}/versions/?limit=100"
    releases = []
    while url:   # newest first, a page of 100 at a time
        page = json.loads(fetch(url))
        releases += [(Release(version, datetime.fromisoformat(v["created_at"]), v["version"]),
                      SpecifierSet(v.get("requires_ansible") or ""))
                     for v in page["data"] if (version := _stable(v["version"]))]
        url = page["links"]["next"] and GALAXY + page["links"]["next"]
    return releases


def uv_pythons(minor: str, run: Run) -> list[Release]:
    """The CPython releases of a minor version ("3.13") uv can download; the default variant only, no dates."""
    listed = json.loads(run(["uv", "python", "list", f"cpython-{minor}", "--only-downloads", "--output-format", "json"]))
    return [Release(Version(e["version"]), None, e["version"]) for e in listed if e.get("variant", "default") == "default"]


def newest(releases: list[Release], allowed: SpecifierSet | None = None) -> Release | None:
    """The latest release (within `allowed`)."""
    return max((r for r in releases if allowed is None or r.version in allowed), key=lambda r: r.version, default=None)


def newer(releases: list[Release], pinned: str, allowed: SpecifierSet | None = None) -> tuple[Release, datetime | None] | None:
    """The latest release after `pinned` (within `allowed`), and when the first one after it came out."""
    after = [r for r in releases if r.version > Version(pinned) and (allowed is None or r.version in allowed)]
    if not after:
        return None
    return max(after, key=lambda r: r.version), min((r.date for r in after if r.date), default=None)
