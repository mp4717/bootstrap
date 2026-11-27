"""Every pinned version of a repo, and which are behind their latest release, and for how long: the engine behind each
*-outdated command. The repo declares its files and the sources of their pins (toolchain.pins); main() looks them up and
prints the report (toolchain.report).

Pre-releases and yanked releases don't count. "Waiting" is the time since the first release newer than the pin came out.
Changes nothing, except with --update: then it writes everything that is behind (versions and their checksums into a
versions.yml, exact == requirements into a pyproject.toml, collection versions into a requirements.yml) and runs uv lock for
every pyproject.toml, or writes nothing at all if a lookup failed. A versions.yml entry that looks like a version and has no
source is reported as not checked, so a new pin can't be forgotten; a source whose entry isn't in the file is an error.
"""

import argparse
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from toolchain.files import (
    read_collections,
    read_requirements,
    read_versions,
    uv_sources,
    write_collections,
    write_requirements,
    write_versions,
)
from toolchain.pins import Pyproject, Requirements, Source, VersionsFile
from toolchain.releases import Fetch, Run, galaxy, http_fetch, newer, newest, pypi, run_command
from toolchain.report import Pin, Report, tilde

VERSION = re.compile(r"\d+(\.\d+)+")   # an entry that looks like a version: checked, or listed as not checked


@dataclass
class Write:
    """What --update does to one file, and what the report says it did ("uv 1.1.0"; nothing for a checksum)."""
    path: Path
    write: Callable[[], None]
    said: list[str] = field(default_factory=list)


class Check:
    """Looks up the pins of each file in turn; one source down doesn't hide what the others say. show(label) is called as
    each lookup starts, table(heading, pins) as each file (or section) is done."""

    def __init__(self, repo: Path, fetch: Fetch, run: Run, show: Callable[[str], None],
                 table: Callable[[str, list[Pin]], None]):
        self.repo, self.fetch, self.run, self.show, self.table = repo, fetch, run, show, table
        self.writes: list[Write] = []
        self.unchecked: list[str] = []
        self.failed: list[str] = []

    def look(self, name: str, label: str, lookup: Callable[[], None]) -> None:
        self.show(label)
        try:
            lookup()
        except Exception as exc:   # one source down doesn't hide what the others say
            self.failed.append(f"{name}: {type(exc).__name__}: {exc}")

    def file(self, file: VersionsFile | Pyproject | Requirements) -> None:
        match file:
            case VersionsFile():
                self.versions(file)
            case Pyproject():
                self.pyproject(file)
            case Requirements():
                self.collections(file)

    def versions(self, file: VersionsFile) -> None:
        """The pins of a versions.yml, in the order of the file; the file's full path is the heading."""
        path = self.repo / file.path
        versions = read_versions(path)
        pins: dict[str, Pin] = {}
        entries: dict[str, str] = {}
        blocks: dict[str, dict[str, str]] = {}
        said: list[str] = []

        def lookup(entry: str, source: Source, pinned: str) -> None:
            releases = source.releases(pinned, self.fetch, self.run)
            pin = pins[entry] = Pin(source.name(pinned), source.kind, pinned, note=source.note(pinned))
            if latest := newest(releases):
                pin.latest = source.value(latest)
            if (checksum := source.checksum) and checksum.entry not in versions.entries | versions.blocks:
                raise LookupError(f"{checksum.entry} not in {tilde(path)}")
            if found := newer(releases, pinned):
                release, pin.since = found
                pin.behind = True
                if checksum:
                    digests = checksum.digests(source, release, list(versions.blocks.get(checksum.entry, {})), self.fetch)
                    (entries if isinstance(digests, str) else blocks)[checksum.entry] = digests
                entries[entry] = source.value(release)
                said.append(f"{pin.name} {entries[entry]}")

        for entry, source in file.pins.items():
            if entry not in versions.entries:
                self.failed.append(f"{entry}: not in {tilde(path)}")
            else:
                pinned = versions.entries[entry]
                self.look(entry, source.name(pinned), lambda e=entry, s=source, p=pinned: lookup(e, s, p))
        self.table(str(path), [pins[entry] for entry in versions.entries if entry in pins])
        checksums = {source.checksum.entry for source in file.pins.values() if source.checksum}
        self.unchecked += [f"{path.name}: {entry}" for entry, value in versions.entries.items()
                           if entry not in file.pins and entry not in checksums and VERSION.fullmatch(value)]
        if entries:
            self.writes.append(Write(path, lambda: write_versions(path, entries, blocks), said))

    def pyproject(self, file: Pyproject) -> None:
        """A pyproject.toml's requirements, a table per section (dependencies, [<extra>], each dependency group,
        build-system); the heading is the file's path, with the section when the file has more than one. A requirement
        from elsewhere ([tool.uv.sources]: a path, a git repo) isn't checked."""
        path = self.repo / file.path
        sections = read_requirements(path)
        elsewhere = {canonicalize_name(name) for name in uv_sources(path)}
        changes: dict[str, str] = {}   # requirement as written -> as --update writes it
        said: list[str] = []
        for section, texts in sections.items():
            pins: list[Pin] = []
            for text in texts:
                req = Requirement(text)
                if canonicalize_name(req.name) not in elsewhere:
                    self.look(text, req.name, lambda t=text, r=req, p=pins: self.requirement(path, t, r, p, changes, said))
            self.table(f"{path} · {section}" if len(sections) > 1 else str(path), pins)

        def write() -> None:   # the lock file, even with no requirement moved: it follows the pyproject.toml
            if changes:
                write_requirements(path, changes)
            self.run(["uv", "lock", "--project", str(path.parent)])

        self.writes.append(Write(path, write, said))

    def requirement(self, path: Path, text: str, req: Requirement, pins: list[Pin], changes: dict[str, str],
                    said: list[str]) -> None:
        """Behind once a newer release is out (a range or a wildcard: once the latest is outside it). --update moves an
        exact == pin; anything else is left to be changed by hand."""
        releases = pypi(req.name, self.fetch)
        specs = list(req.specifier)
        exact = specs[0].version if len(specs) == 1 and specs[0].operator == "==" and "*" not in specs[0].version else None
        pin = Pin(req.name, "", specs[0].version if len(specs) == 1 and specs[0].operator == "==" else str(req.specifier))
        if latest := newest(releases):
            pin.latest = latest.name
        if exact:
            found = newer(releases, exact)
        else:
            inside = newest(releases, req.specifier)
            found = newer(releases, str(inside.version)) if inside else None
        if found:
            release, pin.since = found
            pin.behind = True
            if exact:
                changes[text] = text.replace(f"=={exact}", f"=={release.name}")
                said.append(f"{req.name} {release.name}")
            else:
                pin.note = f"change it by hand, then: uv lock --project {tilde(path.parent)}"
        pins.append(pin)

    def collections(self, file: Requirements) -> None:
        """The collections of an Ansible requirements.yml, compared with the latest release that runs on the toolchain's
        ansible-core; the file's path is the heading. A collection without a version is reported as not checked."""
        path = self.repo / file.path
        try:
            ansible_core = read_versions(self.repo / file.ansible_core_from).entries["ansible_core_version"]
        except (OSError, KeyError) as exc:
            self.failed.append(f"ansible_core_version: {type(exc).__name__}: {exc}")
            return
        core = Version(ansible_core)
        pinned, unpinned = read_collections(path)
        pins: list[Pin] = []
        values: dict[str, str] = {}
        said: list[str] = []

        def lookup(name: str, version: str) -> None:
            releases = galaxy(name, self.fetch)
            fits = [release for release, runs_on in releases if runs_on.contains(core, prereleases=True)]
            pin = Pin(name, "", version)
            if latest := newest(fits):
                pin.latest = latest.name
            if (any_core := newest([release for release, _ in releases])) and (not latest or any_core.version > latest.version):
                pin.note = f"{any_core.name} needs a newer ansible-core than {ansible_core}"
            if found := newer(fits, version):
                release, pin.since = found
                pin.behind = True
                values[name] = release.name
                said.append(f"{name} {release.name}")
            pins.append(pin)

        for name, version in pinned.items():
            self.look(name, name, lambda n=name, v=version: lookup(n, v))
        self.table(str(path), pins)
        self.unchecked += [f"{path.name}: {name}" for name in unpinned]
        if values:
            self.writes.append(Write(path, lambda: write_collections(path, values), said))


def main(argv: list[str] | None, *, files: list[VersionsFile | Pyproject | Requirements], repo: Path, prog: str,
         update_prog: str, source: str, fetch: Fetch = http_fetch, run: Run = run_command, now: datetime | None = None,
         progress: Callable[[str], None] | None = None) -> int:
    """The report of `files` (paths relative to `repo`); exit 0, or 2 when anything could not be checked. prog: the
    command; update_prog: the command that writes the pins (it passes --update); source: the file that declares the pins,
    to teach about a new one; progress: told each lookup as it starts (instead of a spinner)."""
    parser = argparse.ArgumentParser(prog=prog, description="List the pinned versions, and which are behind.")
    parser.add_argument("--update", action="store_true", help="write the newer versions (and their checksums) into the files")
    args = parser.parse_args(argv)
    report = Report(now or datetime.now(UTC))
    with report.lookups(progress) as show:
        check = Check(repo, fetch, run, show, report.table)
        for file in files:
            check.file(file)
    if check.unchecked:
        report.not_checked(source, check.unchecked)
    can_write = any(w.said for w in check.writes)
    if args.update and not check.failed:   # all or nothing: never one pin moved while another couldn't be checked
        for w in check.writes:
            w.write()
            if w.said:
                report.updated(w.path, w.said)
    elif can_write and not args.update:
        report.to_update(update_prog)
    if check.failed:
        report.failed(check.failed, nothing_updated=args.update and can_write)
        return 2
    return 0
