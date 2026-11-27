"""What a repo's *-outdated.py declares, as data: the files that hold its pins, where each pin of a versions.yml is
published, and where the new checksums of a pin come from. bin/toolchain-outdated.py is an example; engine.main checks them."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from toolchain.releases import Fetch, Release, Run, github, pypi, uv_pythons

# Checksums: where the new ones come from once a pin moves. `entry` is what they are written to in versions.yml: one line
# (a str) or a block (a dict: one digest per key the block already has). Patterns take {version} (as 1.2.3), {tag} (the
# release's name where it is published, as v1.2.3) and {key} (a key of the block).


def _fill(pattern: str, release: Release, key: str = "") -> str:
    return pattern.format(version=release.version, tag=release.name, key=key)


def _pick(found: dict[str, str], pattern: str, release: Release, keys: list[str]) -> dict[str, str]:
    """For each key, the digest of its file; a file with no digest is a LookupError."""
    digests = {}
    for key in keys:
        if not (digest := found.get(name := _fill(pattern, release, key))):
            raise LookupError(f"no SHA-256 for {name}")
        digests[key] = digest
    return digests


@dataclass(frozen=True)
class InstallerSha256:
    """The SHA-256 of one file (an installer script), written to a single line."""
    entry: str
    url: str

    def digests(self, release: Release, keys: list[str], fetch: Fetch) -> str:
        return hashlib.sha256(fetch(_fill(self.url, release))).hexdigest()


@dataclass(frozen=True)
class SumsFile:
    """A release's checksum file of `<digest>  <file>` lines, one entry per key of a block."""
    entry: str
    url: str
    file: str

    def digests(self, release: Release, keys: list[str], fetch: Fetch) -> dict[str, str]:
        lines = (line.split() for line in fetch(_fill(self.url, release)).decode().splitlines() if line.strip())
        return _pick({name: digest for digest, name in lines}, self.file, release, keys)


@dataclass(frozen=True)
class AssetDigests:
    """The SHA-256 GitHub lists for each file of a release (no checksum file), one entry per key of a block."""
    entry: str
    repo: str
    file: str

    def digests(self, release: Release, keys: list[str], fetch: Fetch) -> dict[str, str]:
        assets = json.loads(fetch(f"https://api.github.com/repos/{self.repo}/releases/tags/{release.name}"))["assets"]
        return _pick({a["name"]: (a.get("digest") or "").removeprefix("sha256:") for a in assets}, self.file, release, keys)


Checksum = InstallerSha256 | SumsFile | AssetDigests

# Sources: where a versions.yml pin is published. name() is its Pin column in the report, kind its Kind column, value() the
# release as written to versions.yml (and shown as Latest), note() a line under the table.


@dataclass(frozen=True)
class PyPI:
    project: str
    kind: str = "Python package"
    checksum: Checksum | None = None

    def name(self, pinned: str) -> str:
        return self.project

    def releases(self, pinned: str, fetch: Fetch, run: Run) -> list[Release]:
        return pypi(self.project, fetch)

    def value(self, release: Release) -> str:
        return release.name

    def note(self, pinned: str) -> str:
        return ""


@dataclass(frozen=True)
class GitHub:
    repo: str
    checksum: Checksum | None = None
    kind: ClassVar[str] = "GitHub release"

    def name(self, pinned: str) -> str:
        return self.repo

    def releases(self, pinned: str, fetch: Fetch, run: Run) -> list[Release]:
        return github(self.repo, fetch)

    def value(self, release: Release) -> str:
        return str(release.version)   # the tag without its v

    def note(self, pinned: str) -> str:
        return ""


def _minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


@dataclass(frozen=True)
class UvPython:
    """The Python builds this uv can install, of the pinned minor version: 3.14 is not suggested for a 3.13."""
    checksum: ClassVar[None] = None
    kind: ClassVar[str] = "Python, via uv"

    def name(self, pinned: str) -> str:
        return "python"

    def releases(self, pinned: str, fetch: Fetch, run: Run) -> list[Release]:
        return uv_pythons(_minor(pinned), run)

    def value(self, release: Release) -> str:
        return release.name

    def note(self, pinned: str) -> str:
        return f"the latest {_minor(pinned)} this uv can install"


Source = PyPI | GitHub | UvPython

# Files: `path` is relative to the repo engine.main is given.


@dataclass(frozen=True)
class VersionsFile:
    """A versions.yml, and the source of each of its pins (by entry name)."""
    path: str
    pins: dict[str, Source]


@dataclass(frozen=True)
class Pyproject:
    """A pyproject.toml: its requirements, from PyPI (those under [tool.uv.sources] aren't checked)."""
    path: str


@dataclass(frozen=True)
class Requirements:
    """An Ansible requirements.yml: its collections, from Ansible Galaxy, compared with the latest release that runs on
    the ansible_core_version of the versions.yml at `ansible_core_from`."""
    path: str
    ansible_core_from: Path
