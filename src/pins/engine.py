"""Every pinned version of a repo, and which are behind their latest release, and for how long: the engine behind each
*-outdated command. The repo declares its files and the sources of their pins (pins.sources); main() looks them up and
prints the report (pins.report).

Pre-releases and yanked releases don't count. "Waiting" is the time since the first release newer than the pin came out.
Changes nothing, except with --update: then, instead of the tables, it says what it wrote, what it couldn't (a range, a
wildcard: by hand) and what installs it; it writes everything that is behind, or only the pins named after it (as the
report's Pin column has them; case, and - against _, don't matter) — versions and their checksums into a versions.yml, exact
== requirements into a pyproject.toml, collection versions into a requirements.yml — and runs uv lock for every
pyproject.toml. A name that isn't a pin stops it before any lookup. All or nothing: it fetches the new checksums first (the report alone doesn't need them) and writes
nothing if a lookup or a checksum failed; if a write fails (uv lock, say), every file it touched is put back as it was. A
versions.yml entry that looks like a version and has no source is reported as not checked, so a new pin can't be forgotten; a
source whose entry isn't in the file is an error.
"""

import argparse
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from pins.files import (
    read_collections,
    read_requirements,
    read_versions,
    uv_sources,
    write_collections,
    write_requirements,
    write_versions,
)
from pins.releases import Fetch, Run, galaxy, http_fetch, newer, newest, pypi, run_command
from pins.report import Pin, Report, tilde
from pins.sources import Pyproject, Requirements, Source, VersionsFile

VERSION = re.compile(r"\d+(\.\d+)+")   # an entry that looks like a version: checked, or listed as not checked


def pinned_version(path: Path, project: str) -> str:
    """The version a pyproject.toml's dependencies pin (==) `project` to; a LookupError if they don't."""
    for text in read_requirements(path).get("dependencies", []):
        req = Requirement(text)
        specs = list(req.specifier)
        if canonicalize_name(req.name) == canonicalize_name(project) and len(specs) == 1 and specs[0].operator == "==":
            return specs[0].version
    raise LookupError(f"no {project}==<version> in the dependencies of {tilde(path)}")


@dataclass
class Write:
    """What --update does to one file, and what the report says it did ("uv 1.1.0"; nothing for a checksum). checksums:
    (pin, fetch) for each new checksum, fetched before any file is written; touches: every file write() may change (a
    pyproject.toml's uv.lock too), put back if a write fails."""
    path: Path
    write: Callable[[], None]
    said: list[str] = field(default_factory=list)
    checksums: list[tuple[str, Callable[[], None]]] = field(default_factory=list)
    touches: list[Path] = field(default_factory=list)


class Check:
    """Looks up the pins of each file in turn; one source down doesn't hide what the others say. show(label) is called as
    each lookup starts (its label: the pin's name), table(heading, pins) as each file is done. only: the canonical names of
    the pins --update may write (None: every pin); dry: show each label but look nothing up (the names of the pins)."""

    def __init__(self, repo: Path, fetch: Fetch, run: Run, show: Callable[[str], None],
                 table: Callable[[str, list[Pin]], None], only: set[str] | None = None, dry: bool = False):
        self.repo, self.fetch, self.run, self.show, self.table = repo, fetch, run, show, table
        self.only, self.dry = only, dry
        self.writes: list[Write] = []
        self.unchecked: list[str] = []
        self.failed: list[str] = []
        self.by_hand: list[str] = []   # pins behind that --update can't move (a range, a wildcard), with what to do
        self.moving: dict[tuple[Path, str], str] = {}   # (versions.yml, entry) -> the version --update writes there

    def wanted(self, name: str) -> bool:
        """Whether --update may write this pin."""
        return self.only is None or canonicalize_name(name) in self.only

    def look(self, name: str, label: str, lookup: Callable[[], None]) -> None:
        self.show(label)
        if self.dry:
            return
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
        pending: list[tuple[str, Callable[[], None]]] = []   # (entry, fetch its new checksums)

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
                if not self.wanted(pin.name):
                    return
                if checksum:   # fetched by --update only (fetch_checksums): the report doesn't need it
                    keys = list(versions.blocks.get(checksum.entry, {}))

                    def fetch(c=checksum, r=release, k=keys) -> None:
                        digests = c.digests(source, r, k, self.fetch)
                        (entries if isinstance(digests, str) else blocks)[c.entry] = digests

                    pending.append((entry, fetch))
                entries[entry] = self.moving[(path, entry)] = source.value(release)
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
            self.writes.append(Write(path, lambda: write_versions(path, entries, blocks), said, pending, [path]))

    def pyproject(self, file: Pyproject) -> None:
        """A pyproject.toml's requirements in one table, headed by the file's path, in the order of its sections
        (dependencies, each extra, each dependency group, build-system), each pin with its section as its category. A
        requirement from elsewhere ([tool.uv.sources]: a path, a git repo) isn't checked; uv_build follows uv (uv_build)."""
        path = self.repo / file.path
        uv_from = self.repo / file.uv_from if file.uv_from else None   # an absolute uv_from stays as it is
        sections = read_requirements(path)
        elsewhere = {canonicalize_name(name) for name in uv_sources(path)}
        changes: dict[str, str] = {}   # requirement as written -> as --update writes it
        said: list[str] = []
        pins: list[Pin] = []
        for section, texts in sections.items():
            for text in texts:
                req = Requirement(text)
                name = canonicalize_name(req.name)
                if name == "uv-build":
                    self.look(text, req.name, lambda t=text, r=req, s=section: self.uv_build(uv_from, t, r, s, pins, changes, said))
                elif name not in elsewhere:
                    self.look(text, req.name, lambda t=text, r=req, s=section: self.requirement(path, t, r, s, pins, changes, said))
        self.table(str(path), pins)

        def write() -> None:   # the lock file, even with no requirement moved: it follows the pyproject.toml
            if changes:
                write_requirements(path, changes)
            self.run(["uv", "lock", "--project", str(path.parent)])

        self.writes.append(Write(path, write, said, touches=[path, path.parent / "uv.lock"]))

    def requirement(self, path: Path, text: str, req: Requirement, category: str, pins: list[Pin],
                    changes: dict[str, str], said: list[str]) -> None:
        """Behind once a newer release is out (a range or a wildcard: once the latest is outside it). --update moves an
        exact == pin; anything else is left to be changed by hand."""
        releases = pypi(req.name, self.fetch)
        specs = list(req.specifier)
        exact = specs[0].version if len(specs) == 1 and specs[0].operator == "==" and "*" not in specs[0].version else None
        pin = Pin(req.name, "", specs[0].version if len(specs) == 1 and specs[0].operator == "==" else str(req.specifier),
                  category=category)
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
            if not exact:
                pin.note = f"change it by hand, then: uv lock --project {tilde(path.parent)}"
                if self.wanted(req.name):
                    self.by_hand.append(f"{req.name} {pin.pinned}: {pin.note}")
            elif self.wanted(req.name):
                changes[text] = text.replace(f"=={exact}", f"=={release.name}")
                said.append(f"{req.name} {release.name}")
        pins.append(pin)

    def uv_build(self, uv_from: Path | None, text: str, req: Requirement, category: str, pins: list[Pin],
                 changes: dict[str, str], said: list[str]) -> None:
        """The build backend's range follows uv's minor version: uv_version at uv_from, as --update writes it when uv
        moves in the same run (then uv_build moves with it, even if only uv was named)."""
        if uv_from is None:
            raise LookupError("its range follows uv_version: give the Pyproject the versions.yml that has it (uv_from)")
        moving = self.moving.get((uv_from, "uv_version"))
        uv = moving or read_versions(uv_from).entries["uv_version"]
        major, minor = Version(uv).release[:2]
        follows = f">={major}.{minor},<{major}.{minor + 1}"
        pin = Pin(req.name, "", str(req.specifier), latest=str(SpecifierSet(follows)), category=category)
        if req.specifier != SpecifierSet(follows):
            pin.behind = True
            pin.note = f"follows uv {uv} ({tilde(uv_from)})"
            if moving or self.wanted(req.name):
                changes[text] = f"{req.name}{follows}"
                said.append(f"{req.name} {follows}")
        pins.append(pin)

    def collections(self, file: Requirements) -> None:
        """The collections of an Ansible requirements.yml, compared with the latest release that runs on bootstrap's
        ansible-core; the file's path is the heading. A collection without a version is reported as not checked."""
        path = self.repo / file.path
        try:
            ansible_core = pinned_version(self.repo / file.ansible_core_from, "ansible-core")
        except (OSError, LookupError, ValueError) as exc:
            self.failed.append(f"ansible-core: {type(exc).__name__}: {exc}")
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
                if self.wanted(name):
                    values[name] = release.name
                    said.append(f"{name} {release.name}")
            pins.append(pin)

        for name, version in pinned.items():
            self.look(name, name, lambda n=name, v=version: lookup(n, v))
        self.table(str(path), pins)
        self.unchecked += [f"{path.name}: {name}" for name in unpinned]
        if values:
            self.writes.append(Write(path, lambda: write_collections(path, values), said, touches=[path]))

    def fetch_checksums(self) -> None:
        """The new checksums of the pins that move, before anything is written; a failure is one of `failed`."""
        for w in self.writes:
            for name, fetch in w.checksums:
                self.look(name, f"{name} checksums", fetch)

    def write(self) -> str | None:
        """Every file, or none: after a failed write, every file a write touches is put back as it was (a new one
        removed). What went wrong, or None."""
        saved = {path: path.read_bytes() if path.exists() else None for w in self.writes for path in w.touches}
        for w in self.writes:
            try:
                w.write()
            except Exception as exc:
                for path, content in saved.items():
                    if content is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(content)
                detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else ""
                return f"{tilde(w.path)}: {type(exc).__name__}: {exc}" + (f" ({detail})" if detail else "")
        return None


def main(argv: list[str] | None, *, files: list[VersionsFile | Pyproject | Requirements], repo: Path, prog: str,
         update_prog: str, install: str, source: str, fetch: Fetch = http_fetch, run: Run = run_command, now: datetime | None = None,
         progress: Callable[[str], None] | None = None) -> int:
    """The report of `files` (paths relative to `repo`); exit 0, or 2 when anything could not be checked. prog: the
    command; update_prog: the command that writes the pins (it passes --update); install: what puts the new versions on
    the machine, said after they are written; source: the file that declares the pins,
    to teach about a new one; progress: told each lookup as it starts (instead of a spinner)."""
    parser = argparse.ArgumentParser(prog=prog, description="List the pinned versions, and which are behind.")
    parser.add_argument("--update", action="store_true", help="write the newer versions (and their checksums) into the files")
    parser.add_argument("pins", nargs="*", metavar="pin", help="with --update: write only these (as the Pin column has them)")
    args = parser.parse_args(argv)
    only = None
    if args.pins:
        if not args.update:
            parser.error(f"name pins only to write them: {update_prog} {' '.join(args.pins)}")
        names: set[str] = set()   # every pin's name, from the files alone: nothing is looked up
        dry = Check(repo, fetch, run, lambda label: names.add(canonicalize_name(label)), lambda *_: None, dry=True)
        for file in files:
            dry.file(file)
        only = {canonicalize_name(name) for name in args.pins}
        if unknown := [name for name in args.pins if canonicalize_name(name) not in names]:
            parser.error(f"not a pin: {', '.join(unknown)} (the names are in the Pin column of {prog})")
    report = Report(now or datetime.now(UTC))
    with report.lookups(progress) as show:
        # the update says what it wrote, not the tables: they are the report's (prog)
        check = Check(repo, fetch, run, show, (lambda *_: None) if args.update else report.table, only)
        for file in files:
            check.file(file)
    if check.unchecked:
        report.not_checked(source, check.unchecked)
    can_write = any(w.said for w in check.writes)
    if args.update and not check.failed:   # all or nothing: never one pin moved while another couldn't be checked
        with report.lookups(progress) as show:
            check.show = show
            check.fetch_checksums()
    if args.update and not check.failed:
        if error := check.write():
            report.not_written(error)
            return 2
        for w in check.writes:
            if w.said:
                report.updated(w.path, w.said)
        if check.by_hand:
            report.not_updated(check.by_hand)
        if not can_write and not check.by_hand:
            report.up_to_date(named=bool(args.pins))
        report.to_install(install)   # even with nothing new: an earlier update may not be installed yet
    elif can_write and not args.update:
        report.to_update(update_prog)
    if check.failed:
        report.failed(check.failed, nothing_updated=args.update and can_write)
        return 2
    return 0
