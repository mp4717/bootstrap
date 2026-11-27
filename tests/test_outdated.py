"""lib/outdated.py on a made-up toolchain with made-up release listings; never contacts a server."""

import hashlib
import importlib.util
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("toolchain_outdated", REPO / "lib/outdated.py")
assert _spec and _spec.loader
outdated = importlib.util.module_from_spec(_spec)
sys.modules["toolchain_outdated"] = outdated
_spec.loader.exec_module(outdated)

NOW = datetime(2026, 11, 14, 12, tzinfo=UTC)   # the made-up releases all came out at 12:00


def pypi_page(releases: dict[str, str], requires=None, yanked=()):
    """A PyPI answer: version -> the day it came out."""
    return json.dumps({
        "info": {"requires_dist": requires},
        "releases": {version: [{"upload_time_iso_8601": f"{day}T12:00:00.000000Z", "yanked": version in yanked}]
                     for version, day in releases.items()},
    }).encode()


@pytest.fixture
def repo(tmp_path):
    for name, text in {
        "versions.yml": f'''# Pinned versions
bootstrap_uv: "1.0.0"
bootstrap_uv_installer_sha256: "{"a" * 64}"
bootstrap_ansible: "13.0.0"
bootstrap_ansible_core: "2.20.0"     # what runs playbooks
bootstrap_ansible_lint: "26.1.0"
python_version: "3.13.1"
new_tool: "4.5.6"
''',
        "pyproject.toml": '''[project]
name = "toolchain"
dependencies = []
[dependency-groups]
dev = ["ruff==0.1.0", "pytest==9.0.0"]
''',
    }.items():
        (tmp_path / name).write_text(text)
    return tmp_path


PAGES = {
    # 1.2.0rc1 is a pre-release and 1.3.0 was withdrawn: neither counts
    "https://pypi.org/pypi/uv/json": pypi_page({"1.0.0": "2026-01-01", "1.1.0": "2026-11-01", "1.2.0rc1": "2026-11-10",
                                                "1.3.0": "2026-11-11"}, yanked=("1.3.0",)),
    "https://astral.sh/uv/1.1.0/install.sh": b"the installer of 1.1.0",
    "https://pypi.org/pypi/ansible/json": pypi_page({"13.0.0": "2026-01-01", "13.1.0": "2026-08-01", "14.0.0": "2026-10-01"},
                                                    requires=["ansible-core~=2.21.2", "something-else>=1"]),
    "https://pypi.org/pypi/ansible-core/json": pypi_page({"2.20.0": "2026-01-01", "2.20.5": "2026-09-01", "2.21.3": "2026-10-05",
                                                          "2.22.0": "2026-11-01"}),
    "https://pypi.org/pypi/ansible-lint/json": pypi_page({"26.1.0": "2026-01-01"}),
    "https://pypi.org/pypi/ruff/json": pypi_page({"0.1.0": "2026-01-01", "0.2.0": "2026-11-07"}),
    "https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01", "9.0.1": "2026-11-13"}),
}


def uv_python(argv):
    assert argv[:4] == ["uv", "python", "list", "cpython-3.13"]
    return json.dumps([{"version": "3.13.4", "variant": "default"}, {"version": "3.13.9", "variant": "freethreaded"}])


def run(repo, capsys, *argv, pages=PAGES):
    code = outdated.main(list(argv), repo=repo, fetch=lambda url: pages[url], run=uv_python, now=NOW)
    out, err = capsys.readouterr()
    return code, out, err


def lines(text):
    """The report's lines as words: no table rules, no blank lines, single spaces."""
    words = (" ".join(line.split()) for line in text.splitlines())
    return [line for line in words if line and set(line) - set("─━ ")]


def test_needs_no_other_repo(repo, capsys):
    code, out, _ = run(repo, capsys)
    assert code == 0 and "pins checked" in out
    assert sorted(p.name for p in repo.iterdir()) == ["pyproject.toml", "versions.yml"]


def test_lists_what_is_behind_by_kind_in_the_order_of_its_file(repo, capsys):
    _, out, _ = run(repo, capsys)
    header = "Pin Kind Pinned Latest Waiting"
    assert lines(out.split("To paste")[0]) == [
        "Installed by setup-toolchain · versions.yml",
        header,
        "uv astral.sh installer 1.0.0 1.1.0 13 days",   # a program; PyPI only lists its versions
        "ansible Python package 13.0.0 14.0.0 105 days",
        # not 2.22.0, the latest of all, nor 2.20.5: the one the latest ansible is built for
        "ansible-core Python package 2.20.0 2.21.3 40 days",
        "python Python, via uv 3.13.1 3.13.4 ?",
        # the notes, below the table: they don't widen it
        "ansible-core: fits ansible 14.0.0 (2.21.x from 2.21.2)",
        "python: the latest this uv can install",
        "Development tools · pyproject.toml",
        header,
        "ruff Python package 0.1.0 0.2.0 7 days",
        "pytest Python package 9.0.0 9.0.1 1 day",
    ]
    assert "ansible-lint" not in out   # up to date
    assert lines(out)[-1] == "7 pins checked, 6 behind"   # the summary comes last


@pytest.mark.parametrize(("spec", "said"), [("~=2.22.0", "2.22.x"), ("~=2.21.2", "2.21.x from 2.21.2"), ("~=2.22", "2.x from 2.22"),
                                            (">=2.20,<2.22", "<2.22,>=2.20")])
def test_says_a_range_plainly(spec, said):
    from packaging.specifiers import SpecifierSet
    assert outdated.plain(SpecifierSet(spec)) == said


def test_the_rule_ends_with_the_table_not_the_note(repo, capsys):
    _, out, _ = run(repo, capsys)
    table = out.split("Development tools")[0].splitlines()
    rule = next(line for line in table if line.lstrip().startswith("─"))
    assert max(len(line.rstrip()) for line in table if "fits ansible" not in line and "uv can install" not in line) == len(rule.rstrip())


def test_rules_above_and_below_each_table(repo, capsys):
    _, out, _ = run(repo, capsys)
    table = [line.strip() for line in out.split("Development tools")[0].splitlines() if line.strip()]
    header = next(i for i, line in enumerate(table) if line.startswith("Pin "))
    last_row = next(i for i, line in enumerate(table) if line.startswith("python "))
    assert set(table[header - 1]) == {"─"} and set(table[header + 1]) == {"─"} and set(table[last_row + 1]) == {"─"}


def test_prints_the_new_installer_checksum_to_paste(repo, capsys):
    _, out, _ = run(repo, capsys)
    pasted = out.split("To paste into versions.yml\n")[1].split("\n\n")[0].splitlines()
    assert pasted == [f'  bootstrap_uv_installer_sha256: "{hashlib.sha256(b"the installer of 1.1.0").hexdigest()}"   # uv 1.1.0']


def test_says_what_it_doesnt_check(repo, capsys):
    _, out, _ = run(repo, capsys)
    block = out.split("Not checked")[1].split("\n\n")[0].splitlines()
    assert block[0] == " (teach lib/outdated.py where their releases are)" and block[1:] == ["  versions.yml: new_tool"]


def test_prints_each_table_as_soon_as_its_group_is_looked_up(repo, capsys):
    seen = []   # what the report printed when each lookup started

    def fetch(url):
        seen.append((url, capsys.readouterr().out))
        return PAGES[url]

    outdated.main([], repo=repo, fetch=fetch, run=uv_python, now=NOW, progress=lambda _: None)
    before_ruff = "".join(out for url, out in seen[:next(i for i, (u, _) in enumerate(seen) if "ruff" in u) + 1])
    assert "Installed by setup-toolchain" in before_ruff and "Development tools" not in before_ruff
    assert "pins checked" not in "".join(out for _, out in seen)   # the summary at the end


def test_only_the_note_wraps_in_a_narrow_terminal(repo, capsys, monkeypatch):
    # each table fits its own columns to their content; a cell is never broken, only the note wraps
    monkeypatch.setattr(outdated.sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("COLUMNS", "80")
    outdated.main([], repo=repo, fetch=lambda url: PAGES[url], run=uv_python, now=NOW, progress=lambda _: None)
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
    table = lines(out.split("To paste")[0])
    assert "Pin Kind Pinned Latest Waiting" in table
    assert "uv astral.sh installer 1.0.0 1.1.0 13 days" in table
    assert "ruff Python package 0.1.0 0.2.0 7 days" in table
    assert max(len(line) for line in out.split("To paste")[0].splitlines()) <= 80   # the paste lines stay whole


def test_a_listing_that_cant_be_read_fails_but_the_rest_is_still_shown(repo, capsys):
    pages = {url: page for url, page in PAGES.items() if "pytest" not in url}
    code, out, err = run(repo, capsys, pages=pages)
    assert code == 2
    assert "ruff" in out and "pytest" not in out
    assert "Could not be checked:" in err and "pytest==9.0.0: KeyError" in err


def test_shows_each_lookup_while_it_runs(repo, capsys):
    shown = []
    outdated.main([], repo=repo, fetch=lambda url: PAGES[url], run=uv_python, now=NOW, progress=shown.append)
    names = ["ansible", "uv", "ansible-core", "ansible-lint", "python", "ruff", "pytest"]
    assert [shown.index(name) for name in names] == sorted(shown.index(name) for name in names)


def test_no_status_line_when_not_a_terminal(repo, capsys, monkeypatch):
    monkeypatch.setattr(outdated.sys.stderr, "isatty", lambda: False)
    _, _, err = run(repo, capsys)
    assert "Checking" not in err
