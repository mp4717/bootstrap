"""Every pinned version, and which are behind their latest release, and for how long.

Run by bin/toolchain-outdated for this repo's pins:

  versions.yml     PyPI (ansible-core; uv's version list), uv (the Python it can install)
  pyproject.toml   PyPI (the tests' dev group)

Other repos that build on the toolchain import this module for their own pins: Checker looks them
up (also an Ansible requirements.yml's collections, on Galaxy), main() prints the report. Pre-releases and yanked releases don't count. "Waiting" is the time
since the first release newer than the pin came out. Changes nothing, except with --update: then
it writes what Checker.update() recorded: here the newer versions and uv's installer checksum into
versions.yml, and the newer == pins into pyproject.toml (then uv lock; a range is left to be changed
by hand), and the newer collection versions into a requirements.yml. Lines a repo records with Checker.paste are printed to paste by hand. An entry
of versions.yml that looks like a version and isn't checked is reported as not checked, so a new
pin can't be forgotten.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version
from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

Fetch = Callable[[str], bytes]
Run = Callable[[list[str]], str]
Release = tuple[Version, datetime | None, str]   # version, when it came out, its name there (tag, version text)
Steps = Callable[["Checker"], None]

# The report's columns: each table fits them to its own content; Kind only where the pins have one (not
# in a pyproject.toml's tables: all Python packages). A pin's note goes below the table.
COLUMNS = ("Pin", "Kind", "Pinned", "Latest", "Waiting")

# What a pin is, as the report says it: where its releases come from
PACKAGE = "Python package"   # from PyPI
RELEASE = "GitHub release"
PYTHON_ITSELF = "Python, via uv"   # the builds uv downloads
UV_INSTALLER = "astral.sh installer"   # uv: a program, installed by its own installer; PyPI only lists its versions
GALAXY = "https://galaxy.ansible.com"

VERSION = re.compile(r"\d+(\.\d+)+")   # an entry that looks like a version: checked, or listed as not checked


@dataclass
class Pin:
    group: str
    name: str
    kind: str    # PACKAGE, RELEASE, PYTHON_ITSELF or UV_INSTALLER; "" in a pyproject.toml (all Python packages)
    pinned: str
    latest: str = ""   # the newest release (within what is allowed), even if it is the pinned one
    behind: bool = False
    since: datetime | None = None   # when the first newer release came out; None if unknown
    note: str = ""
    where: str = ""   # its entry in the group's file, for finish(order=…)
    by_hand: bool = False   # --update can't move it (a range): its note says how


def http_fetch(url: str) -> bytes:
    headers = {"User-Agent": "toolchain-outdated"}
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


def pypi(name: str, fetch: Fetch) -> list[Release]:
    """The project's stable releases."""
    data = json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))
    releases = []
    for text, files in data["releases"].items():
        files = [f for f in files if not f["yanked"]]
        if files and (version := _stable(text)):
            releases.append((version, min(datetime.fromisoformat(f["upload_time_iso_8601"]) for f in files), text))
    return releases


def github(repo: str, fetch: Fetch) -> list[Release]:
    data = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=100"))
    return [(version, datetime.fromisoformat(r["published_at"]), r["tag_name"])
            for r in data if not r["draft"] and not r["prerelease"] and (version := _stable(r["tag_name"]))]


def galaxy(name: str, fetch: Fetch) -> list[tuple[Release, SpecifierSet]]:
    """A collection's stable releases on Ansible Galaxy, each with the ansible-core versions it runs on."""
    namespace, collection = name.split(".")
    url = f"{GALAXY}/api/v3/plugin/ansible/content/published/collections/index/{namespace}/{collection}/versions/?limit=100"
    releases = []
    while url:   # newest first, a page of 100 at a time
        page = json.loads(fetch(url))
        releases += [((version, datetime.fromisoformat(v["created_at"]), v["version"]), SpecifierSet(v.get("requires_ansible") or ""))
                     for v in page["data"] if (version := _stable(v["version"]))]
        url = page["links"]["next"] and GALAXY + page["links"]["next"]
    return releases


def newest(releases: list[Release], allowed: SpecifierSet | None = None) -> Release | None:
    """The latest release (within `allowed`)."""
    return max((r for r in releases if allowed is None or r[0] in allowed), key=lambda r: r[0], default=None)


def newer(releases: list[Release], pinned: str, allowed: SpecifierSet | None = None) -> tuple[Release, datetime | None] | None:
    """The latest release after `pinned` (within `allowed`), and when the first one after it came out."""
    after = [r for r in releases if r[0] > Version(pinned) and (allowed is None or r[0] in allowed)]
    if not after:
        return None
    return max(after, key=lambda r: r[0]), min((r[1] for r in after if r[1]), default=None)


def tilde(text: str | Path) -> str:
    """A path (or a group: a path with " · section") as shown: the home folder as ~."""
    home = str(Path.home())
    text = str(text)
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


def set_pins(path: Path, values: dict[str, str]) -> None:
    """Write new values into a versions.yml: only the quoted value on each `name: "…"` line changes."""
    text = path.read_text()
    for name, value in values.items():
        text, found = re.subn(rf'^({name}: *")[^"]*(")', rf"\g<1>{value}\g<2>", text, count=1, flags=re.MULTILINE)
        assert found, f"{name} not in {path}"
    path.write_text(text)


def set_requirements(path: Path, values: dict[str, str]) -> None:
    """Write new requirements into a pyproject.toml: each quoted requirement ("ruff==0.17.5") replaced as a whole."""
    text = path.read_text()
    for old, new in values.items():
        assert text.count(f'"{old}"') == 1, f"{old} not once in {path}"
        text = text.replace(f'"{old}"', f'"{new}"')
    path.write_text(text)


# A collection in an Ansible requirements.yml, as Checker.collections reads it (and set_collections writes it)
COLLECTION = re.compile(r'^  - name: ([\w.]+)\n    version: "([^"]+)"', re.MULTILINE)


def set_collections(path: Path, values: dict[str, str]) -> None:
    """Write new versions into an Ansible requirements.yml: only the quoted version of each collection changes."""
    text = path.read_text()
    for name, version in values.items():
        text, found = re.subn(rf'^(  - name: {re.escape(name)}\n    version: ")[^"]*(")', rf"\g<1>{version}\g<2>", text,
                              count=1, flags=re.MULTILINE)
        assert found, f"{name} not in {path}"
    path.write_text(text)


def read_versions(path: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    """A versions.yml as setup-toolchain reads it, one line each: its entries, and the keys of each checksum
    block (<name>_sha256:, its entries indented below it)."""
    text = path.read_text()
    entries = dict(re.findall(r'^(\w+): *"([^"]+)"', text, re.MULTILINE))
    blocks = re.findall(r"^(\w+_sha256):\n((?:  .*\n)+)", text, re.MULTILINE)
    return entries, {name: re.findall(r"^  (\w+):", body, re.MULTILINE) for name, body in blocks}


class Checker:
    """Looks the pins up one group after the other. show(label) is called as each lookup starts,
    done(group, its pins) as each group is finished."""

    def __init__(self, fetch: Fetch, run: Run, show: Callable[[str], None] = lambda _: None,
                 done: Callable[[str, list[Pin]], None] = lambda group, pins: None, prog: str = "toolchain-outdated"):
        self.fetch, self.run, self.show, self.done, self.prog = fetch, run, show, done, prog
        self.pins: list[Pin] = []   # in the order they are reported
        self.paste: dict[str, list[str]] = {}   # file -> lines to paste into it
        self.updates: dict[Path, list[tuple[str, str, str]]] = {}   # file -> (entry, new value, what it says: "uv 1.1.0" or "")
        self.how: dict[Path, str] = {}   # file --update can't write -> how to update it, under its tables with a pin behind
        self.unchecked: list[str] = []
        self.failed: list[str] = []
        self._group: list[Pin] = []

    def look(self, name: str, label: str, lookup: Callable[[], None]) -> None:
        self.show(label)
        try:
            lookup()
        except Exception as exc:   # one source down doesn't hide what the others say
            self.failed.append(f"{name}: {type(exc).__name__}: {exc}")

    @property
    def behind(self) -> list[Pin]:
        return [p for p in self.pins if p.behind]

    def add(self, pin: Pin) -> None:
        self._group.append(pin)

    def finish(self, group: str, order: list[str] | None = None) -> None:
        """The group is done: report its pins, in `order` of their entries if given."""
        members, self._group = [b for b in self._group if b.group == group], [b for b in self._group if b.group != group]
        if order:
            members.sort(key=lambda b: order.index(b.where))
        self.pins += members
        self.done(group, members)

    def howto(self, path: Path, how: str) -> None:
        self.how[path] = how

    def file_of(self, group: str) -> Path | None:
        """The file a group is from: the group is its path, with " · section" for a part of it."""
        return next((path for path in self.how if group == str(path) or group.startswith(f"{path} · ")), None)

    def update(self, path: Path, entry: str, value: str, said: str = "") -> None:
        """A new value --update writes into the versions.yml at `path`; `said` names it in the report ("" for a checksum)."""
        self.updates.setdefault(path, []).append((entry, value, said))

    def unlisted(self, label: str, entries: dict[str, str], known: set[str]) -> None:
        self.unchecked += [f"{label}: {entry}" for entry, value in entries.items()
                           if entry not in known and VERSION.fullmatch(value)]

    def requirement(self, path: Path, group: str, text: str) -> None:
        """A requirement of the pyproject.toml at `path`: behind once a newer release is out (a range: once the latest
        is outside it). --update moves a == pin; a range is left to be changed by hand."""
        req = Requirement(text)

        def lookup() -> None:
            releases = pypi(req.name, self.fetch)
            specs = list(req.specifier)
            pin = Pin(group, req.name, "", str(req.specifier).removeprefix("=="))
            if len(specs) == 1 and specs[0].operator == "==" and "*" not in specs[0].version:
                found = newer(releases, specs[0].version)
            else:
                inside = newest(releases, req.specifier)
                found = newer(releases, str(inside[0])) if inside else None
            if latest := newest(releases):
                pin.latest = latest[2]
            if found:
                pin.behind, pin.since = True, found[1]
                if len(specs) == 1 and specs[0].operator == "==":
                    self.update(path, text, text.replace(f"=={specs[0].version}", f"=={found[0][2]}"), f"{req.name} {found[0][2]}")
                else:
                    pin.by_hand, pin.note = True, f"a range: change it by hand, then: uv lock --project {tilde(path.parent)}"
            self.add(pin)

        self.look(text, req.name, lookup)

    def collections(self, path: Path, ansible_core: str) -> None:
        """The collections of an Ansible requirements.yml (each as  - name: <ns.name> / version: "<version>"),
        compared with the latest release that runs on `ansible_core`; --update moves them. The file's path is
        the heading. An entry it can't read that way is reported as not checked."""
        text = path.read_text()
        group, core = str(path), Version(ansible_core)
        for name, pinned in COLLECTION.findall(text):

            def lookup(name: str = name, pinned: str = pinned) -> None:
                releases = galaxy(name, self.fetch)
                fits = [release for release, runs_on in releases if runs_on.contains(core, prereleases=True)]
                pin = Pin(group, name, "", pinned)
                if latest := newest(fits):
                    pin.latest = latest[2]
                if (any_core := newest([release for release, _ in releases])) and (not latest or any_core[0] > latest[0]):
                    pin.note = f"{any_core[2]} needs a newer ansible-core than {ansible_core}"
                if found := newer(fits, pinned):
                    pin.behind, pin.since = True, found[1]
                    self.update(path, name, found[0][2], f"{name} {found[0][2]}")
                self.add(pin)

            self.look(name, name, lookup)
        self.finish(group)
        listed = {name for name, _ in COLLECTION.findall(text)}
        self.unchecked += [f"{path.name}: {name}" for name in re.findall(r"^  - name: (\S+)", text, re.MULTILINE) if name not in listed]

    def pyproject(self, path: Path) -> None:
        """A pyproject.toml's requirements, a group per section: dependencies, each dependency group (by its
        name), build-system. The heading is the file's path, with the section when the file has more than one."""
        project = tomllib.loads(path.read_text())
        sections = {"dependencies": project.get("project", {}).get("dependencies", []),
                    **project.get("dependency-groups", {}),
                    "build-system": project.get("build-system", {}).get("requires", [])}
        sections = {name: reqs for name, reqs in sections.items() if reqs}
        for name, reqs in sections.items():
            group = f"{path} · {name}" if len(sections) > 1 else str(path)
            for text in reqs:
                self.requirement(path, group, text)
            self.finish(group)


# This repo's pins
PYPI = {"bootstrap_uv": "uv", "bootstrap_ansible_core": "ansible-core"}
PYTHON = "python_version"


def toolchain_steps(repo: Path) -> Steps:
    def steps(c: Checker) -> None:
        tools, _ = read_versions(repo / "versions.yml")
        setup = str(repo / "versions.yml")   # the group's heading: the file's full path

        def versions_pypi(entry: str, project: str) -> None:
            releases = pypi(project, c.fetch)
            pin = Pin(setup, project, UV_INSTALLER if entry == "bootstrap_uv" else PACKAGE, tools[entry], where=entry)
            c.add(pin)
            pin.latest = latest[2] if (latest := newest(releases)) else ""
            if found := newer(releases, tools[entry]):
                (_, _, latest), pin.since = found
                pin.behind = True
                c.update(repo / "versions.yml", entry, latest, f"{project} {latest}")
                if entry == "bootstrap_uv":   # one script for every platform; it checks the download against its own checksums
                    digest = hashlib.sha256(c.fetch(f"https://astral.sh/uv/{latest}/install.sh")).hexdigest()
                    c.update(repo / "versions.yml", "bootstrap_uv_installer_sha256", digest)

        def versions_python() -> None:
            minor = ".".join(tools[PYTHON].split(".")[:2])
            listed = json.loads(c.run(["uv", "python", "list", f"cpython-{minor}", "--only-downloads", "--output-format", "json"]))
            versions = [Version(e["version"]) for e in listed if e.get("variant", "default") == "default"]
            pin = Pin(setup, "python", PYTHON_ITSELF, tools[PYTHON], note=f"the latest {minor} this uv can install", where=PYTHON)
            if versions:
                pin.latest, pin.behind = str(max(versions)), max(versions) > Version(tools[PYTHON])
            if pin.behind:
                c.update(repo / "versions.yml", PYTHON, pin.latest, f"python {pin.latest}")
            c.add(pin)

        # uv, the Python it installs, then ansible-core on that Python
        if "bootstrap_uv" in tools:
            c.look("bootstrap_uv", "uv", lambda: versions_pypi("bootstrap_uv", "uv"))
        if PYTHON in tools:
            c.look(PYTHON, "python", versions_python)
        if "bootstrap_ansible_core" in tools:
            c.look("bootstrap_ansible_core", "ansible-core", lambda: versions_pypi("bootstrap_ansible_core", "ansible-core"))
        c.finish(setup, order=list(tools))   # in the order of the file
        c.unlisted("versions.yml", tools, {*PYPI, PYTHON})
        c.pyproject(repo / "pyproject.toml")

    return steps


def main(argv: list[str] | None = None, repo: Path | None = None, fetch: Fetch = http_fetch, run: Run = run_command,
         now: datetime | None = None, progress: Callable[[str], None] | None = None, *,
         prog: str = "toolchain-outdated", update_prog: str = "toolchain-update", steps: Steps | None = None,
         source: str = "src/toolchain/outdated.py") -> int:
    """The report: a table per group as soon as it is looked up, the lines to paste, what isn't checked, how to update.
    prog/update_prog/steps/source: another repo's report command, the command that writes its pins (it passes
    --update), its pins (Checker calls), and the file to teach about new pins."""
    parser = argparse.ArgumentParser(prog=prog, description="List the pinned versions, and which are behind.")
    parser.add_argument("--update", action="store_true", help="write the newer versions (and checksums) into versions.yml and pyproject.toml")
    args = parser.parse_args(argv)
    now = now or datetime.now(UTC)
    steps = steps or toolchain_steps(repo or Path(__file__).resolve().parents[2])
    # Colors and the spinner only in a terminal; elsewhere (a pipe, a file) plain text, wide enough not to wrap.
    # The spinner is on the report's console, which prints each table above it.
    out = Console(highlight=False, width=None if sys.stdout.isatty() else 200)
    err = Console(stderr=True, highlight=False, width=None if sys.stderr.isatty() else 200)

    def wait_cell(b: Pin) -> Text:
        if not b.behind:
            return Text("")
        if b.since is None:
            return Text("?")
        days = (now - b.since).days
        return Text(f"{days} day" + ("" if days == 1 else "s"))

    def table(group: str, members: list[Pin]) -> None:
        if not members:
            return
        # the heading (the group: <file's path>[ · <section>]) on its own line: a Table title wraps to the table's width
        out.print(Text(f" {tilde(group)}"))   # one space: in line with the table's text, notes and hints
        t = Table(box=box.HORIZONTALS, show_edge=True, header_style="dim", pad_edge=False)
        kinds = any(b.kind for b in members)
        waiting = any(b.behind for b in members)   # all up to date: nothing to wait for
        for header in COLUMNS:
            if (header != "Kind" or kinds) and (header != "Waiting" or waiting):
                t.add_column(header, no_wrap=True, **({"justify": "right", "style": "dim"} if header == "Waiting" else {}))
        for b in members:
            # Pinned's color says it: green up to date, yellow behind
            t.add_row(Text(b.name), *([Text(b.kind, style="dim")] if kinds else []),
                      Text(b.pinned, style="yellow" if b.behind else "green"), Text(b.latest), *([wait_cell(b)] if waiting else []))
        out.print(t)
        for b in members:   # below the table, so a long note doesn't widen it; one space: in line with the table's text
            if b.note:
                out.print(Text.assemble(" ", (f"{b.name}: ", "dim"), (b.note, "dim italic")))
        path = c.file_of(group)
        if path and any(b.behind and not b.by_hand for b in members):
            out.print(Text.assemble(" ", ("To update: ", "dim"), c.how[path]))
        out.print()

    if progress is None and out.is_terminal:
        with out.status("Checking …") as spinner:   # which lookup is going on; gone once all are done
            c = Checker(fetch, run, lambda label: spinner.update(f"Checking {label} …"), table, prog)
            steps(c)
    else:
        c = Checker(fetch, run, progress or (lambda _: None), table, prog)
        steps(c)
    for where, lines in c.paste.items():
        out.print(Text(f"To paste into {where}", style="bold"))
        for line in lines:
            out.print(Text(f"  {line}"), soft_wrap=True)
        out.print()
    if c.unchecked:
        out.print(Text(f"Not checked (teach {source} where their releases are)", style="bold yellow"))
        for line in c.unchecked:
            out.print(Text(f"  {line}"), soft_wrap=True)
        out.print()
    if args.update and not c.failed:   # all or nothing: never one pin moved while another couldn't be checked
        for path, changes in c.updates.items():
            if path.suffix == ".toml":   # a pyproject.toml: its requirements as written, then its lock file
                set_requirements(path, {entry: value for entry, value, _ in changes})
                c.run(["uv", "lock", "--project", str(path.parent)])
            elif path.name == "requirements.yml":   # an Ansible requirements.yml: its collections' versions
                set_collections(path, {entry: value for entry, value, _ in changes})
            else:
                set_pins(path, {entry: value for entry, value, _ in changes})
            out.print(Text(f"Updated {tilde(path)}:", style="green"), soft_wrap=True)   # as the blocks above: items below it
            for _, _, said in changes:
                if said:   # "" for a checksum
                    out.print(Text(f"  {said}", style="green"))
    elif c.updates and not args.update:   # one line for every file it writes; one space: in line with the tables
        out.print(Text.assemble(" ", ("To update: ", "dim"), update_prog))
    if c.failed:
        err.print(Text("Could not be checked:", style="bold red"))
        for line in c.failed:
            err.print(Text(f"  {line}"), soft_wrap=True)
        if args.update and c.updates:
            err.print(Text("Nothing updated: not every pin could be checked.", style="bold red"))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
