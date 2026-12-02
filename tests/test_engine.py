"""pins.engine on small made-up repos with made-up release listings; never contacts a server."""

import json
import subprocess
from datetime import UTC, datetime

from pins import engine
from pins.sources import AssetDigests, GitHub, PyPI, Pyproject, Requirements, SumsFile, VersionsFile

NOW = datetime(2026, 11, 14, 12, tzinfo=UTC)   # the made-up releases all came out at 12:00


def pypi_page(releases: dict[str, str]):
    """A PyPI answer: version -> the day it came out."""
    return json.dumps({"releases": {version: [{"upload_time_iso_8601": f"{day}T12:00:00.000000Z", "yanked": False}]
                                    for version, day in releases.items()}}).encode()


def github_page(releases: dict[str, str]):
    """A GitHub releases answer: tag -> the day it came out."""
    return json.dumps([{"tag_name": tag, "published_at": f"{day}T12:00:00Z", "draft": False, "prerelease": False}
                       for tag, day in releases.items()]).encode()


def lines(text):
    """The report's lines as words: no table rules, no blank lines, single spaces."""
    words = (" ".join(line.split()) for line in text.splitlines())
    return [line for line in words if line and set(line) - set("─━ ")]


class Commands:
    """A fake run: records the commands; uv lock does nothing."""

    def __init__(self):
        self.ran = []

    def __call__(self, argv):
        self.ran.append(argv)
        assert argv[:2] == ["uv", "lock"]
        return ""


def check(repo, capsys, files, *argv, pages, run=None):
    code = engine.main(list(argv), files=files, repo=repo, prog="x-outdated", update_prog="x-update", install="x-setup", source="bin/x-outdated.py",
                       fetch=lambda url: pages[url], run=run or Commands(), now=NOW, progress=lambda _: None)
    out, err = capsys.readouterr()
    return code, out, err


def test_a_table_entry_missing_from_the_file_is_an_error(tmp_path, capsys):
    versions = tmp_path / "versions.yml"
    versions.write_text('tool_version: "1.0.0"\n')
    files = [VersionsFile("versions.yml", {"tool_version": PyPI("tool"), "gone_version": PyPI("gone")})]
    pages = {"https://pypi.org/pypi/tool/json": pypi_page({"1.0.0": "2026-01-01", "1.1.0": "2026-11-01"})}
    code, out, err = check(tmp_path, capsys, files, "--update", pages=pages)
    assert code == 2
    assert "gone_version" in err.split("Could not be checked:")[1]
    assert versions.read_text() == 'tool_version: "1.0.0"\n'
    code, out, err = check(tmp_path, capsys, files, pages=pages)   # the report
    assert code == 2 and "gone_version" in err
    assert "tool Python package 1.0.0 1.1.0 13 days" in lines(out)   # the rest is still shown


def test_a_path_sourced_requirement_is_skipped(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text('''[project]
name = "x"
[dependency-groups]
dev = ["bootstrap[dev]", "pytest==9.0.0"]
[tool.uv.sources]
bootstrap = { path = "../bootstrap", editable = true }
''')
    pages = {"https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01"})}
    code, out, _ = check(tmp_path, capsys, [Pyproject("pyproject.toml")], pages=pages)
    assert code == 0
    assert lines(out) == [str(tmp_path / "pyproject.toml"), "Pin Pinned Latest", "pytest 9.0.0 9.0.0"]


def test_a_wildcard_pin_is_left_by_hand(tmp_path, capsys):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "x"\ndependencies = ["ruff==0.1.*"]\n')
    before = pyproject.read_text()
    pages = {"https://pypi.org/pypi/ruff/json": pypi_page({"0.1.0": "2026-01-01", "0.2.0": "2026-11-07"})}
    code, out, _ = check(tmp_path, capsys, [Pyproject("pyproject.toml")], pages=pages)
    assert code == 0
    assert lines(out) == [str(pyproject), "Pin Pinned Latest Waiting", "ruff 0.1.* 0.2.0 7 days",
                          f"ruff: change it by hand, then: uv lock --project {tmp_path}"]   # nothing --update could write
    commands = Commands()
    code, out, _ = check(tmp_path, capsys, [Pyproject("pyproject.toml")], "--update", pages=pages, run=commands)
    assert code == 0 and pyproject.read_text() == before and "Updated" not in out


RESTIC = '''restic_version: "0.19.1"   # from GitHub
restic_sha256:   # per platform
  darwin_arm64: "aa"
  linux_amd64: "bb"
'''
RESTIC_FILES = [VersionsFile("versions.yml", {"restic_version": GitHub("restic/restic", checksum=SumsFile(
    "restic_sha256", "SHA256SUMS", "restic_{version}_{key}.bz2"))})]
RESTIC_PAGES = {
    "https://api.github.com/repos/restic/restic/releases?per_page=100": github_page({"v0.19.1": "2026-01-01",
                                                                                     "v0.20.0": "2026-11-01"}),
    "https://github.com/restic/restic/releases/download/v0.20.0/SHA256SUMS": (
        b"cc  restic_0.20.0_darwin_arm64.bz2\ndd  restic_0.20.0_linux_amd64.bz2\nee  restic_0.20.0_windows_amd64.zip\n"),
}


def test_update_writes_a_checksum_block(tmp_path, capsys):
    versions = tmp_path / "versions.yml"
    versions.write_text(RESTIC)
    code, out, _ = check(tmp_path, capsys, RESTIC_FILES, "--update", pages=RESTIC_PAGES)
    assert code == 0
    assert versions.read_text() == RESTIC.replace("0.19.1", "0.20.0").replace('"aa"', '"cc"').replace('"bb"', '"dd"')
    assert f"Updated {versions}:\n  restic/restic 0.20.0\n" in out


def test_update_writes_asset_digests(tmp_path, capsys):
    versions = tmp_path / "versions.yml"
    text = 'restic_browser_version: "0.3.3"\nrestic_browser_sha256:\n  macOS: "aa"\n  linux: "bb"\n'
    versions.write_text(text)
    files = [VersionsFile("versions.yml", {"restic_browser_version": GitHub("emuell/restic-browser", checksum=AssetDigests(
        "restic_browser_sha256", "Restic-Browser-{tag}-{key}.zip"))})]
    assets = [{"name": f"Restic-Browser-v0.4.0-{key}.zip", "digest": f"sha256:{digest}"}
              for key, digest in {"macOS": "cc", "linux": "dd", "windows": "ee"}.items()]
    pages = {
        "https://api.github.com/repos/emuell/restic-browser/releases?per_page=100": github_page({"v0.3.3": "2026-01-01",
                                                                                                "v0.4.0": "2026-11-01"}),
        "https://api.github.com/repos/emuell/restic-browser/releases/tags/v0.4.0": json.dumps({"assets": assets}).encode(),
    }
    code, out, _ = check(tmp_path, capsys, files, "--update", pages=pages)
    assert code == 0
    assert versions.read_text() == text.replace("0.3.3", "0.4.0").replace('"aa"', '"cc"').replace('"bb"', '"dd"')
    assert "emuell/restic-browser 0.4.0" in lines(out)


def test_a_missing_checksum_key_fails_the_lookup(tmp_path, capsys):
    versions = tmp_path / "versions.yml"
    versions.write_text(RESTIC)
    url = "https://github.com/restic/restic/releases/download/v0.20.0/SHA256SUMS"
    pages = {**RESTIC_PAGES, url: b"cc  restic_0.20.0_darwin_arm64.bz2\n"}
    code, _, err = check(tmp_path, capsys, RESTIC_FILES, "--update", pages=pages)
    assert code == 2 and versions.read_text() == RESTIC
    assert "restic_version: LookupError" in err


def test_a_github_recipe_on_another_source_is_not_checked(tmp_path, capsys):
    versions = tmp_path / "versions.yml"
    versions.write_text(RESTIC)
    files = [VersionsFile("versions.yml", {"restic_version": PyPI("restic", checksum=SumsFile(
        "restic_sha256", "SHA256SUMS", "restic_{version}_{key}.bz2"))})]
    pages = {"https://pypi.org/pypi/restic/json": pypi_page({"0.19.1": "2026-01-01", "0.20.0": "2026-11-01"})}
    code, _, err = check(tmp_path, capsys, files, "--update", pages=pages)
    assert code == 2 and versions.read_text() == RESTIC
    assert "restic_version: LookupError: SumsFile needs a GitHub release, not a Python package" in " ".join(err.split())


def test_update_locks_every_pyproject(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["pytest==9.0.0"]\n')
    pages = {"https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01"})}
    commands = Commands()
    code, out, _ = check(tmp_path, capsys, [Pyproject("pyproject.toml")], "--update", pages=pages, run=commands)
    assert code == 0 and commands.ran == [["uv", "lock", "--project", str(tmp_path)]]
    assert "Updated" not in out   # the lock file brought up to date, nothing to say


def galaxy_page(versions: dict[str, tuple[str, str]], next_offset=None):
    """A Galaxy answer, newest first: version -> (the day it came out, the ansible-core it needs)."""
    return json.dumps({
        "data": [{"version": v, "created_at": f"{day}T12:00:00Z", "requires_ansible": needs} for v, (day, needs) in versions.items()],
        "links": {"next": f"/next?offset={next_offset}" if next_offset else None},
    }).encode()


INDEX = "https://galaxy.ansible.com/api/v3/plugin/ansible/content/published/collections/index"
GALAXY_PAGES = {
    f"{INDEX}/community/general/versions/?limit=100": galaxy_page(
        {"3.0.0": ("2026-11-10", ">=2.99.0"), "2.1.0rc1": ("2026-11-01", ">=2.16"), "2.0.0": ("2026-10-15", ">=2.16")}, 100),
    "https://galaxy.ansible.com/next?offset=100": galaxy_page({"1.0.0": ("2026-01-01", ">=2.10")}),   # the second page
    f"{INDEX}/ansible/posix/versions/?limit=100": galaxy_page({"2.0.0": ("2026-01-01", ">=2.16")}),
}
REQUIREMENTS = '''collections:
  - name: community.general
    version: "1.0.0"
  - name: ansible.posix
    version: "2.0.0"
  - name: some.unpinned
'''


def check_collections(tmp_path, capsys, *argv):
    (tmp_path / "requirements.yml").write_text(REQUIREMENTS)
    toolchain = tmp_path / "bootstrap/ansible"   # bootstrap's Ansible toolchain: the ansible-core the collections must run on
    toolchain.mkdir(parents=True)
    (toolchain / "pyproject.toml").write_text('[project]\ndependencies = ["ansible-core==2.22.0", "cryptography<51"]\n')
    files = [Requirements("requirements.yml", ansible_core_from=toolchain / "pyproject.toml")]
    code, out, _ = check(tmp_path, capsys, files, *argv, pages=GALAXY_PAGES)
    return code, out, tmp_path / "requirements.yml"


def test_collections_need_an_exact_ansible_core_pin(tmp_path, capsys):
    (tmp_path / "requirements.yml").write_text(REQUIREMENTS)
    (tmp_path / "toolchain.toml").write_text('[project]\ndependencies = ["ansible-core>=2.20"]\n')
    code, _, err = check(tmp_path, capsys, [Requirements("requirements.yml", ansible_core_from=tmp_path / "toolchain.toml")],
                         pages=GALAXY_PAGES)
    assert code == 2 and "ansible-core: LookupError: no ansible-core==<version> in the dependencies of" in " ".join(err.split())


def test_collections_are_compared_with_the_latest_that_runs_on_the_pinned_ansible_core(tmp_path, capsys):
    code, out, requirements = check_collections(tmp_path, capsys)
    assert code == 0
    assert lines(out)[:6] == [
        str(requirements),
        "Pin Pinned Latest Waiting",
        "community.general 1.0.0 2.0.0 30 days",   # not 3.0.0 (a newer ansible-core) nor 2.1.0rc1 (a pre-release)
        "ansible.posix 2.0.0 2.0.0",
        "community.general: 3.0.0 needs a newer ansible-core than 2.22.0",
        "Not checked (teach bin/x-outdated.py where their releases are)",
    ]
    assert "requirements.yml: some.unpinned" in lines(out)   # no version: nothing to compare
    assert lines(out)[-2:] == ["To update all pins: x-update", "To update selected pins: x-update pin1 pin2 ..."]


def test_update_writes_the_newer_collection_versions(tmp_path, capsys):
    code, out, requirements = check_collections(tmp_path, capsys, "--update")
    assert code == 0
    assert requirements.read_text() == REQUIREMENTS.replace('version: "1.0.0"', 'version: "2.0.0"')
    assert f"Updated {requirements}:\n  community.general 2.0.0\n" in out


def test_the_report_alone_fetches_no_checksum(tmp_path, capsys):
    # the checksums are fetched by --update only: the report needs just the releases
    (tmp_path / "versions.yml").write_text(RESTIC)
    url = "https://github.com/restic/restic/releases/download/v0.20.0/SHA256SUMS"
    pages = {u: page for u, page in RESTIC_PAGES.items() if u != url}
    code, out, err = check(tmp_path, capsys, RESTIC_FILES, pages=pages)
    assert code == 0 and err == ""
    assert "restic/restic GitHub release 0.19.1 0.20.0 13 days" in lines(out)
    assert lines(out)[-2:] == ["To update all pins: x-update", "To update selected pins: x-update pin1 pin2 ..."]


def test_a_failed_write_leaves_every_file_as_it_was(tmp_path, capsys):
    versions, pyproject, lock = tmp_path / "versions.yml", tmp_path / "pyproject.toml", tmp_path / "uv.lock"
    versions.write_text('tool_version: "1.0.0"\n')
    pyproject.write_text('[project]\nname = "x"\ndependencies = ["pytest==9.0.0"]\n')
    lock.write_text("the lock\n")
    files = [VersionsFile("versions.yml", {"tool_version": PyPI("tool")}), Pyproject("pyproject.toml")]
    pages = {"https://pypi.org/pypi/tool/json": pypi_page({"1.0.0": "2026-01-01", "1.1.0": "2026-11-01"}),
             "https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01", "9.1.0": "2026-11-01"})}

    def uv_lock_fails(argv):   # after the versions.yml and the pyproject.toml were written, and with uv.lock half done
        lock.write_text("half a lock\n")
        raise subprocess.CalledProcessError(1, argv, stderr="error: No solution found\n")

    code, out, err = check(tmp_path, capsys, files, "--update", pages=pages, run=uv_lock_fails)
    assert code == 2
    assert versions.read_text() == 'tool_version: "1.0.0"\n'
    assert pyproject.read_text() == '[project]\nname = "x"\ndependencies = ["pytest==9.0.0"]\n'
    assert lock.read_text() == "the lock\n"
    assert "Updated" not in out
    assert f"{pyproject}: CalledProcessError" in " ".join(err.split()) and "No solution found" in err
    assert "Nothing updated" in err


def test_a_new_lock_file_is_removed_when_a_write_fails(tmp_path, capsys):
    pyproject, lock = tmp_path / "pyproject.toml", tmp_path / "uv.lock"
    pyproject.write_text('[project]\nname = "x"\ndependencies = ["pytest==9.0.0"]\n')
    pages = {"https://pypi.org/pypi/pytest/json": pypi_page({"9.0.0": "2026-01-01", "9.1.0": "2026-11-01"})}

    def uv_lock_fails(argv):
        lock.write_text("half a lock\n")
        raise subprocess.CalledProcessError(1, argv)

    code, _, _ = check(tmp_path, capsys, [Pyproject("pyproject.toml")], "--update", pages=pages, run=uv_lock_fails)
    assert code == 2 and not lock.exists()


def test_uv_build_without_the_uv_it_follows_is_an_error(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n[build-system]\nrequires = ["uv_build>=0.13,<0.14"]\n')
    code, _, err = check(tmp_path, capsys, [Pyproject("pyproject.toml")], pages={})
    assert code == 2 and "uv_build>=0.13,<0.14: LookupError: its range follows uv_version" in " ".join(err.split())
