"""bin/bootstrap-outdated.py (bootstrap's own pins) on a made-up copy of this repo with made-up release listings; never contacts
a server."""

import hashlib
import importlib.util
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

NOW = datetime(2026, 11, 14, 12, tzinfo=UTC)   # the made-up releases all came out at 12:00

SCRIPT = Path(__file__).resolve().parents[1] / "bin/bootstrap-outdated.py"
_spec = importlib.util.spec_from_file_location("bootstrap_outdated", SCRIPT)   # a script, not a module: loaded by its path
outdated = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outdated)


def pypi_page(releases: dict[str, str], yanked=()):
    """A PyPI answer: version -> the day it came out."""
    return json.dumps({
        "releases": {version: [{"upload_time_iso_8601": f"{day}T12:00:00.000000Z", "yanked": version in yanked}]
                     for version, day in releases.items()},
    }).encode()


@pytest.fixture
def repo(tmp_path):
    for name, text in {
        "versions.yml": f'''# Pinned versions
uv_version: "1.0.0"
uv_installer_sha256: "{"a" * 64}"
python_version: "3.13.1"
new_tool: "4.5.6"
''',
        "pyproject.toml": '''[project]
name = "bootstrap"
dependencies = ["rich==15.0.0"]
[project.optional-dependencies]
dev = ["ruff==0.1.0", "pytest==9.0.0"]
''',
        "ansible/pyproject.toml": '''[project]
name = "ansible-toolchain"
dependencies = ["ansible-core==2.20.0", "cryptography<51"]
[dependency-groups]
lint = ["ansible-lint==26.1.0"]
''',
    }.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


PAGES = {
    # 1.2.0rc1 is a pre-release and 1.3.0 was withdrawn: neither counts
    "https://pypi.org/pypi/uv/json": pypi_page({"1.0.0": "2026-01-01", "1.1.0": "2026-11-01", "1.2.0rc1": "2026-11-10",
                                                "1.3.0": "2026-11-11"}, yanked=("1.3.0",)),
    "https://astral.sh/uv/1.1.0/install.sh": b"the installer of 1.1.0",
    "https://pypi.org/pypi/ansible-core/json": pypi_page({"2.20.0": "2026-01-01", "2.20.5": "2026-09-01", "2.21.3": "2026-10-05",
                                                          "2.22.0": "2026-11-01"}),
    "https://pypi.org/pypi/cryptography/json": pypi_page({"50.0.2": "2026-09-30"}),
    "https://pypi.org/pypi/ansible-lint/json": pypi_page({"26.1.0": "2026-01-01"}),
    "https://pypi.org/pypi/rich/json": pypi_page({"15.0.0": "2026-01-01"}),
    "https://pypi.org/pypi/ruff/json": pypi_page({"0.1.0": "2026-01-01", "0.2.0": "2026-11-07"}),
    "https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01", "9.0.1": "2026-11-13"}),
}


LOCKED = []   # the uv lock commands --update ran


def uv_python(argv):
    if argv[:2] == ["uv", "lock"]:
        LOCKED.append(argv)
        return ""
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
    assert code == 0 and "To update all pins: bootstrap-update" in lines(out)
    assert sorted(p.name for p in repo.iterdir()) == ["ansible", "pyproject.toml", "versions.yml"]


def test_lists_every_pin_by_kind_in_the_order_of_its_file(repo, capsys):
    _, out, _ = run(repo, capsys)
    header = "Pin Kind Pinned Latest Waiting"
    assert lines(out.split("Not checked")[0]) == [
        str(repo / "versions.yml"),   # the file's full path: unambiguous, and a terminal can open it
        header,
        "uv astral.sh installer 1.0.0 1.1.0 13 days",   # a program; PyPI only lists its versions
        "python Python, via uv 3.13.1 3.13.4 ?",
        # the notes, below the table: they don't widen it
        "python: the latest 3.13 this uv can install",   # its minor version stays: 3.14 is not suggested
        str(repo / "ansible/pyproject.toml"),   # the Ansible toolchain: what runs the playbooks, and the lint group
        "Pin Category Pinned Latest Waiting",
        "ansible-core dependencies 2.20.0 2.22.0 74 days",   # 74 days: since 2.20.5, the first release after the pin
        "cryptography <51 50.0.2",   # a range the latest is inside: not behind
        "ansible-lint lint group 26.1.0 26.1.0",
        str(repo / "pyproject.toml"),   # one table, a Category per section; all Python packages: no Kind
        "Pin Category Pinned Latest Waiting",
        "rich dependencies 15.0.0 15.0.0",
        "ruff dev extra 0.1.0 0.2.0 7 days",
        "pytest 9.0.0 9.0.1 1 day",   # the same category as the row above: said once
    ]
    assert lines(out)[-2:] == ["To update all pins: bootstrap-update",   # at the end, for every file; no summary
                              "To update selected pins: bootstrap-update pin1 pin2 ..."]


def test_paths_in_the_home_folder_start_with_a_tilde(repo, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(repo.parent))
    _, out, _ = run(repo, capsys)
    assert f"~/{repo.name}/versions.yml" in [line.strip() for line in out.splitlines()]   # the heading
    _, out, _ = run(repo, capsys, "--update")
    assert f"Updated ~/{repo.name}/pyproject.toml:" in [line.strip() for line in out.splitlines()]
    assert str(repo) not in out


def test_a_table_with_nothing_behind_has_no_waiting_column(repo, capsys):
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("ruff==0.1.0", "ruff==0.2.0").replace("pytest==9.0.0", "pytest==9.0.1"))
    _, out, _ = run(repo, capsys)
    table = lines(out.split(str(pyproject))[1])
    assert table[:4] == ["Pin Category Pinned Latest", "rich dependencies 15.0.0 15.0.0", "ruff dev extra 0.2.0 0.2.0",
                         "pytest 9.0.1 9.0.1"]
    assert "Pin Kind Pinned Latest Waiting" in lines(out)   # versions.yml has pins behind: its table keeps it


def test_update_writes_the_newer_versions_and_uvs_installer_checksum(repo, capsys):
    before = (repo / "versions.yml").read_text()
    code, out, _ = run(repo, capsys, "--update")
    assert code == 0
    digest = hashlib.sha256(b"the installer of 1.1.0").hexdigest()
    expected = (before.replace('uv_version: "1.0.0"', 'uv_version: "1.1.0"')
                .replace(f'uv_installer_sha256: "{"a" * 64}"', f'uv_installer_sha256: "{digest}"')
                .replace('python_version: "3.13.1"', 'python_version: "3.13.4"'))
    assert (repo / "versions.yml").read_text() == expected   # comments and the other lines as they were
    assert '"ansible-core==2.22.0"' in (repo / "ansible/pyproject.toml").read_text()
    said = out.splitlines()
    at = said.index(f"Updated {repo / 'versions.yml'}:")   # flush left; then one line per new version
    assert said[at + 1:at + 4] == ["  uv 1.1.0", "  python 3.13.4", f"Updated {repo / 'ansible/pyproject.toml'}:"]


def test_without_update_nothing_is_written(repo, capsys):
    before = (repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()
    run(repo, capsys)
    assert ((repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()) == before


def test_with_update_no_table_says_how_to_update(repo, capsys):
    _, out, _ = run(repo, capsys, "--update")
    assert not any(line.startswith("To update") for line in lines(out))   # done: it says what it updated
    assert [line.rstrip() for line in out.splitlines()][-5:] == [f"Updated {repo / 'pyproject.toml'}:", "  ruff 0.2.0",
                                                                 "  pytest 9.0.1", "",
                                                                 "To install: bootstrap (then commit, push, and run it on the other machines)"]


def test_update_bumps_pyprojects_pins_and_locks(repo, capsys):
    LOCKED.clear()
    before = (repo / "pyproject.toml").read_text()
    _, out, _ = run(repo, capsys, "--update")
    assert (repo / "pyproject.toml").read_text() == before.replace("ruff==0.1.0", "ruff==0.2.0").replace("pytest==9.0.0",
                                                                                                       "pytest==9.0.1")
    assert LOCKED == [["uv", "lock", "--project", str(repo / "ansible")], ["uv", "lock", "--project", str(repo)]]
    assert f"Updated {repo / 'pyproject.toml'}:\n  ruff 0.2.0\n  pytest 9.0.1\n" in out


def test_update_writes_nothing_when_a_lookup_failed(repo, capsys):
    before = (repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()
    pages = {url: page for url, page in PAGES.items() if "ansible-core" not in url}
    code, _, err = run(repo, capsys, "--update", pages=pages)
    assert code == 2 and ((repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()) == before
    assert "Nothing updated: not every pin could be checked" in " ".join(err.split())


def test_says_what_it_doesnt_check(repo, capsys):
    _, out, _ = run(repo, capsys)
    block = out.split("Not checked")[1].split("\n\n")[0].splitlines()
    assert block[0] == " (teach bin/bootstrap-outdated.py where their releases are)" and block[1:] == ["  versions.yml: new_tool"]


def test_prints_each_table_as_soon_as_its_group_is_looked_up(repo, capsys):
    seen = []   # what the report printed when each lookup started

    def fetch(url):
        seen.append((url, capsys.readouterr().out))
        return PAGES[url]

    outdated.main([], repo=repo, fetch=fetch, run=uv_python, now=NOW, progress=lambda _: None)
    before_ruff = "".join(out for url, out in seen[:next(i for i, (u, _) in enumerate(seen) if "ruff" in u) + 1])
    assert str(repo / "versions.yml") in before_ruff and str(repo / "pyproject.toml") not in before_ruff
    assert "To update" not in "".join(out for _, out in seen)   # the hint at the end


def test_only_the_note_wraps_in_a_narrow_terminal(repo, capsys, monkeypatch):
    # each table fits its own columns to their content; a cell is never broken, only the note wraps
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("COLUMNS", "80")
    outdated.main([], repo=repo, fetch=lambda url: PAGES[url], run=uv_python, now=NOW, progress=lambda _: None)
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
    table = lines(out.split("Not checked")[0])
    assert "Pin Kind Pinned Latest Waiting" in table
    assert "uv astral.sh installer 1.0.0 1.1.0 13 days" in table
    assert "ruff dev extra 0.1.0 0.2.0 7 days" in table
    assert max(len(line) for line in out.split("Not checked")[0].splitlines()) <= 80   # the tables; the lines after them stay whole


def test_a_listing_that_cant_be_read_fails_but_the_rest_is_still_shown(repo, capsys):
    pages = {url: page for url, page in PAGES.items() if "pytest" not in url}
    code, out, err = run(repo, capsys, pages=pages)
    assert code == 2
    assert any(line.startswith("ruff ") for line in lines(out)) and not any(line.startswith("pytest ") for line in lines(out))
    assert "Could not be checked:" in err and "pytest==9.0.0: KeyError" in err


def test_shows_each_lookup_while_it_runs(repo, capsys):
    shown = []
    outdated.main([], repo=repo, fetch=lambda url: PAGES[url], run=uv_python, now=NOW, progress=shown.append)
    names = ["uv", "python", "ansible-core", "rich", "ruff", "pytest"]   # as in the files
    assert [shown.index(name) for name in names] == sorted(shown.index(name) for name in names)


def test_update_with_names_writes_only_those_pins(repo, capsys):
    LOCKED.clear()
    before = (repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()
    code, out, _ = run(repo, capsys, "--update", "Ruff", "ansible_core")   # case, and _ against -, don't matter
    assert code == 0
    assert (repo / "versions.yml").read_text() == before[0]   # not uv nor python
    assert '"ansible-core==2.22.0"' in (repo / "ansible/pyproject.toml").read_text()
    assert (repo / "pyproject.toml").read_text() == before[1].replace("ruff==0.1.0", "ruff==0.2.0")   # not pytest
    assert LOCKED == [["uv", "lock", "--project", str(repo / "ansible")], ["uv", "lock", "--project", str(repo)]]
    assert "pytest 9.0.1" not in lines(out) and "ruff 0.2.0" in lines(out)
    assert "Pin Kind Pinned Latest Waiting" not in lines(out)   # no tables: they are bootstrap-outdated's


def test_a_named_pin_brings_its_checksum(repo, capsys):
    run(repo, capsys, "--update", "uv")
    digest = hashlib.sha256(b"the installer of 1.1.0").hexdigest()
    text = (repo / "versions.yml").read_text()
    assert 'uv_version: "1.1.0"' in text and f'uv_installer_sha256: "{digest}"' in text
    assert 'python_version: "3.13.1"' in text


def test_a_name_that_is_not_a_pin_stops_before_any_lookup(repo, capsys):
    before = (repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()
    fetched = []
    with pytest.raises(SystemExit) as stopped:
        outdated.main(["--update", "ruff", "rufff"], repo=repo, fetch=fetched.append, run=uv_python, now=NOW)
    assert stopped.value.code == 2 and fetched == []
    assert "not a pin: rufff" in capsys.readouterr().err
    assert ((repo / "versions.yml").read_text(), (repo / "pyproject.toml").read_text()) == before


def test_names_need_update(repo, capsys):
    with pytest.raises(SystemExit) as stopped:
        outdated.main(["ruff"], repo=repo, fetch=lambda url: PAGES[url], run=uv_python, now=NOW)
    assert stopped.value.code == 2 and "bootstrap-update ruff" in capsys.readouterr().err


def test_no_install_hint_when_the_update_failed(repo, capsys):
    pages = {url: page for url, page in PAGES.items() if "ansible-core" not in url}
    _, out, _ = run(repo, capsys, "--update", pages=pages)
    assert "To install" not in out


def test_update_shows_no_tables_only_what_it_did(repo, capsys):
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("pytest==9.0.0", "pytest>=9,<9.0.1"))   # behind, and a range
    _, out, _ = run(repo, capsys, "--update")
    said = lines(out)
    assert not any(line.startswith("Pin ") for line in said)
    assert said[said.index("Not updated:") + 1] == f"pytest <9.0.1,>=9: change it by hand, then: uv lock --project {repo}"
    assert said[-1].startswith("To install: bootstrap")


def test_update_says_when_there_is_nothing_to_update(repo, capsys):
    _, out, _ = run(repo, capsys, "--update", "rich")   # up to date
    assert lines(out)[-2:] == ["Nothing to update: the pins named are up to date.",
                               "To install: bootstrap (then commit, push, and run it on the other machines)"]
    assert "Not checked (teach bin/bootstrap-outdated.py where their releases are)" in lines(out)   # still said


@pytest.fixture
def with_uv_build(repo):
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + '[build-system]\nrequires = ["uv_build>=1.0,<1.1"]\n')
    return repo


def test_uv_build_follows_the_uv_the_update_writes(with_uv_build, capsys):
    _, out, _ = run(with_uv_build, capsys)
    assert "uv_build build-system <1.1,>=1.0 <1.2,>=1.1 ?" in lines(out)   # uv moves to 1.1.0: uv_build with it
    assert f"uv_build: follows uv 1.1.0 ({with_uv_build / 'versions.yml'})" in lines(out)


def test_naming_uv_moves_uv_build_too(with_uv_build, capsys):
    _, out, _ = run(with_uv_build, capsys, "--update", "uv")
    pyproject = (with_uv_build / "pyproject.toml").read_text()
    assert 'requires = ["uv_build>=1.1,<1.2"]' in pyproject and "ruff==0.1.0" in pyproject
    assert "uv_build >=1.1,<1.2" in lines(out)


def test_uv_build_stays_when_other_pins_are_named(with_uv_build, capsys):
    run(with_uv_build, capsys, "--update", "ruff")
    assert 'requires = ["uv_build>=1.0,<1.1"]' in (with_uv_build / "pyproject.toml").read_text()
