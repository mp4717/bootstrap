"""The report of a *-outdated command: a table per file (or section of a pyproject.toml) as soon as it is looked up, what
isn't checked, what was updated (or the command that updates), and what couldn't be checked (on stderr)."""

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

# The report's columns: each table fits them to its own content; Category only where the pins are in more than one (a
# pyproject.toml's sections: each group of rows separated by a rule, its category on its first row), Kind only where the
# pins have one (not in a pyproject.toml's table: all Python packages), Waiting only where a pin is behind. A pin's note goes
# below the table.
COLUMNS = ("Pin", "Category", "Kind", "Pinned", "Latest", "Waiting")


@dataclass
class Pin:
    name: str
    kind: str    # "Python package", "GitHub release", …; "" where all are the same (a pyproject.toml, a requirements.yml)
    pinned: str
    latest: str = ""   # the newest release (within what is allowed), even if it is the pinned one
    behind: bool = False
    since: datetime | None = None   # when the first newer release came out; None if unknown
    note: str = ""
    category: str = ""   # a pyproject.toml's section: "dependencies", "dev group", …; "" elsewhere


def tilde(text: str | Path) -> str:
    """A path as shown: the home folder as ~."""
    home = str(Path.home())
    text = str(text)
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


class Report:
    def __init__(self, now: datetime):
        self.now = now
        # Colors and the spinner only in a terminal; elsewhere (a pipe, a file) plain text, wide enough not to wrap.
        self.out = Console(highlight=False, width=None if sys.stdout.isatty() else 200)
        self.err = Console(stderr=True, highlight=False, width=None if sys.stderr.isatty() else 200)

    @contextmanager
    def lookups(self, progress: Callable[[str], None] | None) -> Iterator[Callable[[str], None]]:
        """Where to say which lookup starts: `progress` if given, else a spinner in a terminal (on the report's console,
        which prints each table above it; gone once all are done), else nowhere."""
        if progress is None and self.out.is_terminal:
            with self.out.status("Checking …") as spinner:
                yield lambda label: spinner.update(f"Checking {label} …")
        else:
            yield progress or (lambda _: None)

    def _waiting(self, pin: Pin) -> Text:
        if not pin.behind:
            return Text("")
        if pin.since is None:
            return Text("?")
        days = (self.now - pin.since).days
        return Text(f"{days} day" + ("" if days == 1 else "s"))

    def table(self, heading: str, pins: list[Pin]) -> None:
        if not pins:
            return
        # the heading (the file's path) on its own line: a Table title wraps to the table's width
        self.out.print(Text(f" {tilde(heading)}"))   # one space: in line with the table's text and notes
        t = Table(box=box.HORIZONTALS, show_edge=True, header_style="dim", pad_edge=False)
        categories = len({p.category for p in pins}) > 1
        kinds = any(p.kind for p in pins)
        waiting = any(p.behind for p in pins)   # all up to date: nothing to wait for
        shown = {"Category": categories, "Kind": kinds, "Waiting": waiting}
        for header in COLUMNS:
            if shown.get(header, True):
                t.add_column(header, no_wrap=True, **({"justify": "right", "style": "dim"} if header == "Waiting" else {}))
        for i, p in enumerate(pins):
            first = i == 0 or pins[i - 1].category != p.category   # of its category: says it
            last = i == len(pins) - 1 or pins[i + 1].category != p.category   # a rule below it
            # Pinned's color says it: green up to date, yellow behind
            t.add_row(Text(p.name), *([Text(p.category if first else "", style="dim")] if categories else []),
                      *([Text(p.kind, style="dim")] if kinds else []),
                      Text(p.pinned, style="yellow" if p.behind else "green"), Text(p.latest),
                      *([self._waiting(p)] if waiting else []), end_section=categories and last)
        self.out.print(t)
        for p in pins:   # below the table, so a long note doesn't widen it; one space: in line with the table's text
            if p.note:
                self.out.print(Text.assemble(" ", (f"{p.name}: ", "dim"), (p.note, "dim italic")))
        self.out.print()

    def not_checked(self, source: str, lines: list[str]) -> None:
        self.out.print(Text(f"Not checked (teach {source} where their releases are)", style="bold yellow"))
        for line in lines:
            self.out.print(Text(f"  {line}"), soft_wrap=True)
        self.out.print()

    def updated(self, path: Path, said: list[str]) -> None:
        self.out.print(Text(f"Updated {tilde(path)}:", style="green"), soft_wrap=True)   # as the blocks above: items below it
        for line in said:
            self.out.print(Text(f"  {line}", style="green"))

    def not_updated(self, lines: list[str]) -> None:
        """Pins behind that --update can't move (a range, a wildcard)."""
        self.out.print(Text("Not updated:", style="yellow"))
        for line in lines:
            self.out.print(Text(f"  {line}"), soft_wrap=True)

    def up_to_date(self, named: bool) -> None:
        self.out.print(Text("Nothing to update: " + ("the pins named are" if named else "every pin is") + " up to date.",
                            style="green"))

    def to_install(self, install: str) -> None:
        """After every update that didn't fail: what puts the versions in the files on this machine."""
        self.out.print()
        self.out.print(Text.assemble(("To install: ", "dim"), install), soft_wrap=True)

    def to_update(self, update_prog: str) -> None:
        """For every file it writes: all pins, or the ones named; one space: in line with the tables."""
        self.out.print(Text.assemble(" ", ("To update all pins: ", "dim"), update_prog))
        self.out.print(Text.assemble(" ", ("To update selected pins: ", "dim"), f"{update_prog} pin1 pin2 ..."))

    def not_written(self, error: str) -> None:
        self.err.print(Text("Could not be written:", style="bold red"))
        self.err.print(Text(f"  {error}"), soft_wrap=True)
        self.err.print(Text("Nothing updated: every file is as it was.", style="bold red"))

    def failed(self, lines: list[str], nothing_updated: bool) -> None:
        self.err.print(Text("Could not be checked:", style="bold red"))
        for line in lines:
            self.err.print(Text(f"  {line}"), soft_wrap=True)
        if nothing_updated:
            self.err.print(Text("Nothing updated: not every pin could be checked.", style="bold red"))
