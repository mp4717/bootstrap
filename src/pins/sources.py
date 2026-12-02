"""What a repo's *-outdated.py declares, as data: the files that hold its pins, where each pin of a versions.yml is
published, and where the new checksums of a pin come from. bin/bootstrap-outdated.py is an example; engine.main checks them."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from pins.releases import Fetch, Release, Run, github, pypi, uv_pythons

# Checksums: where the new ones come from once a pin moves. `entry` is what they are written to in versions.yml: one line
# (a str) or a block (a dict: one digest per key the block already has). Patterns take {version} (as 1.2.3), {tag} (the
# release's name where it is published, as v1.2.3) and {key} (a key of the block). digests() is given the pin's source: a
# recipe that reads a GitHub release (SumsFile, AssetDigests) takes its repo from there.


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


def _repo(recipe: object, source: "Source") -> str:
    """The GitHub repo of the source a recipe reads a release of; any other source is a LookupError (not checked)."""
    if not isinstance(source, GitHub):
        raise LookupError(f"{type(recipe).__name__} needs a GitHub release, not a {source.kind}")
    return source.repo


@dataclass(frozen=True)
class InstallerSha256:
    """The SHA-256 of one file (an installer script), written to a single line."""
    entry: str
    url: str

    def digests(self, source: "Source", release: Release, keys: list[str], fetch: Fetch) -> str:
        return hashlib.sha256(fetch(_fill(self.url, release))).hexdigest()


@dataclass(frozen=True)
class SumsFile:
    """A checksum file of `<digest>  <file>` lines, attached to the GitHub release as `asset`; one entry per key of a
    block."""
    entry: str
    asset: str
    file: str

    def digests(self, source: "Source", release: Release, keys: list[str], fetch: Fetch) -> dict[str, str]:
        url = f"https://github.com/{_repo(self, source)}/releases/download/{release.name}/{_fill(self.asset, release)}"
        lines = (line.split() for line in fetch(url).decode().splitlines() if line.strip())
        return _pick({name: digest for digest, name in lines}, self.file, release, keys)


@dataclass(frozen=True)
class AssetDigests:
    """The SHA-256 GitHub lists for each file of a release (no checksum file), one entry per key of a block."""
    entry: str
    file: str

    def digests(self, source: "Source", release: Release, keys: list[str], fetch: Fetch) -> dict[str, str]:
        url = f"https://api.github.com/repos/{_repo(self, source)}/releases/tags/{release.name}"
        assets = json.loads(fetch(url))["assets"]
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
    """A pyproject.toml: its requirements, from PyPI (those under [tool.uv.sources] aren't checked). The build backend,
    uv_build, isn't looked up: its range follows uv's minor version (>=0.13,<0.14 for uv 0.13.x, as uv's docs recommend),
    the uv_version of the versions.yml at `uv_from` (relative to the repo, or an absolute Path: another repo's). A
    pyproject.toml with uv_build needs it; list it after that versions.yml, so a uv that moves takes uv_build along."""
    path: str
    uv_from: str | Path | None = None


@dataclass(frozen=True)
class Requirements:
    """An Ansible requirements.yml: its collections, from Ansible Galaxy, compared with the latest release that runs on
    the ansible-core pinned (==) in the dependencies of the pyproject.toml at `ansible_core_from`. Unlike the other paths,
    `ansible_core_from` is an absolute Path: that file is in another repo (bootstrap's ansible/pyproject.toml)."""
    path: str
    ansible_core_from: Path
