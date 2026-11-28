"""pins.files on made-up files."""

import pytest

from pins import files

VERSIONS = '''restic_version: "0.1.0"   # from GitHub
restic_sha256:   # per platform
  darwin_arm64: "aa"
  linux_amd64: "bb"
other: "1.0"
'''


def test_read_versions_has_entries_and_blocks(tmp_path):
    path = tmp_path / "versions.yml"
    path.write_text(VERSIONS)
    versions = files.read_versions(path)
    assert versions.entries == {"restic_version": "0.1.0", "other": "1.0"}
    assert versions.blocks == {"restic_sha256": {"darwin_arm64": "aa", "linux_amd64": "bb"}}


def test_write_keeps_comments_and_other_lines(tmp_path):
    path = tmp_path / "versions.yml"
    path.write_text(VERSIONS)
    files.write_versions(path, {"restic_version": "0.2.0"}, {"restic_sha256": {"darwin_arm64": "cc", "linux_amd64": "dd"}})
    assert path.read_text() == VERSIONS.replace("0.1.0", "0.2.0").replace('"aa"', '"cc"').replace('"bb"', '"dd"')


def test_write_refuses_an_unknown_key(tmp_path):
    path = tmp_path / "versions.yml"
    path.write_text(VERSIONS)
    with pytest.raises(KeyError):
        files.write_versions(path, {"restic_version": "0.2.0"}, {"restic_sha256": {"windows": "ee"}})
    assert path.read_text() == VERSIONS


def test_write_refuses_an_unknown_name(tmp_path):
    path = tmp_path / "versions.yml"
    path.write_text(VERSIONS)
    with pytest.raises(KeyError):
        files.write_versions(path, {"missing": "1"}, {})
    with pytest.raises(KeyError):
        files.write_versions(path, {}, {"missing_sha256": {"a": "1"}})
    assert path.read_text() == VERSIONS


PYPROJECT = '''[project]
name = "x"
dependencies = ["packaging==26.4"]
[project.optional-dependencies]
dev = ["pytest==9.2.0", "ruff==0.17.6"]
empty = []
[dependency-groups]
docs = ["mkdocs==1.0"]
[build-system]
requires = ["uv_build>=0.13,<0.14"]
[tool.uv.sources]
private = { path = "../private" }
'''


def test_read_requirements_names_each_section_by_its_category(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(PYPROJECT)
    assert files.read_requirements(path) == {
        "dependencies": ["packaging==26.4"], "dev extra": ["pytest==9.2.0", "ruff==0.17.6"], "docs group": ["mkdocs==1.0"],
        "build-system": ["uv_build>=0.13,<0.14"]}


def test_uv_sources(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(PYPROJECT)
    assert files.uv_sources(path) == {"private"}
    path.write_text("[project]\nname = 'x'\n")
    assert files.uv_sources(path) == set()


def test_write_requirements_replaces_each_quoted_requirement_once(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(PYPROJECT)
    files.write_requirements(path, {"ruff==0.17.6": "ruff==0.18.0"})
    assert path.read_text() == PYPROJECT.replace("ruff==0.17.6", "ruff==0.18.0")
    with pytest.raises(ValueError):
        files.write_requirements(path, {"ruff==0.17.6": "ruff==0.19.0"})   # no longer there


REQUIREMENTS = '''collections:
  - name: community.general
    version: "1.0.0"
  - name: ansible.posix
    version: "2.0.0"
  - name: some.unpinned
'''


def test_collections_are_read_and_written(tmp_path):
    path = tmp_path / "requirements.yml"
    path.write_text(REQUIREMENTS)
    assert files.read_collections(path) == ({"community.general": "1.0.0", "ansible.posix": "2.0.0"}, ["some.unpinned"])
    files.write_collections(path, {"community.general": "2.0.0"})
    assert path.read_text() == REQUIREMENTS.replace('version: "1.0.0"', 'version: "2.0.0"')
    with pytest.raises(KeyError):
        files.write_collections(path, {"some.unpinned": "1"})
