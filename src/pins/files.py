"""The files that hold pins: versions.yml (and its checksum blocks), pyproject.toml, an Ansible requirements.yml. Reading them,
and writing new values into them: only the quoted values change, every other character stays."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

# A collection in an Ansible requirements.yml
COLLECTION = re.compile(r'^  - name: ([\w.]+)\n    version: "([^"]+)"', re.MULTILINE)
ENTRY = re.compile(r'^(\w+): *"([^"]*)"', re.MULTILINE)
# a checksum block: its name line (a comment may follow), then its indented `key: "value"` lines
BLOCK = re.compile(r"^(\w+_sha256):[ \t]*(?:#.*)?\n((?:  .*\n?)+)", re.MULTILINE)


@dataclass
class Versions:
    entries: dict[str, str]
    blocks: dict[str, dict[str, str]]   # name_sha256 -> key -> digest, in file order


def read_versions(path: Path) -> Versions:
    """A versions.yml as bootstrap reads it: `name: "value"` lines, and checksum blocks (name_sha256: with
    `  key: "value"` lines below it)."""
    text = path.read_text()
    blocks = {m[1]: dict(re.findall(r'^  (\w+): *"([^"]*)"', m[2], re.MULTILINE)) for m in BLOCK.finditer(text)}
    return Versions(dict(ENTRY.findall(text)), blocks)


def write_versions(path: Path, entries: dict[str, str], blocks: dict[str, dict[str, str]]) -> None:
    """Write new values into a versions.yml: only the quoted values change. A name or key not in the file is a KeyError
    (and nothing is written)."""
    text = path.read_text()
    for name, value in entries.items():
        text, found = re.subn(rf'^({re.escape(name)}: *")[^"]*(")', lambda m, v=value: m[1] + v + m[2], text,
                              count=1, flags=re.MULTILINE)
        if not found:
            raise KeyError(f"{name} not in {path}")
    for name, keys in blocks.items():
        block = re.search(rf"^{re.escape(name)}:[ \t]*(?:#.*)?\n((?:  .*\n?)+)", text, re.MULTILINE)
        if not block:
            raise KeyError(f"{name} not in {path}")
        body = block[1]
        for key, value in keys.items():
            body, found = re.subn(rf'^(  {re.escape(key)}: *")[^"]*(")', lambda m, v=value: m[1] + v + m[2], body,
                                  count=1, flags=re.MULTILINE)
            if not found:
                raise KeyError(f"{name}.{key} not in {path}")
        text = text[:block.start(1)] + body + text[block.end(1):]
    path.write_text(text)


def read_requirements(path: Path) -> dict[str, list[str]]:
    """A pyproject.toml's requirements by section, named as the report's Category column shows it: dependencies,
    "<name> extra" for each optional-dependencies extra, "<name> group" for each dependency group, build-system. Empty
    sections are left out."""
    project = tomllib.loads(path.read_text())
    sections = {
        "dependencies": project.get("project", {}).get("dependencies", []),
        **{f"{extra} extra": reqs for extra, reqs in project.get("project", {}).get("optional-dependencies", {}).items()},
        **{f"{name} group": [r for r in reqs if isinstance(r, str)] for name, reqs in project.get("dependency-groups", {}).items()},
        "build-system": project.get("build-system", {}).get("requires", []),
    }
    return {name: reqs for name, reqs in sections.items() if reqs}


def uv_sources(path: Path) -> set[str]:
    """The names under [tool.uv.sources]: packages that don't come from PyPI."""
    return set(tomllib.loads(path.read_text()).get("tool", {}).get("uv", {}).get("sources", {}))


def write_requirements(path: Path, values: dict[str, str]) -> None:
    """Write new requirements into a pyproject.toml: each quoted requirement ("ruff==0.17.5") replaced as a whole. One that
    isn't there exactly once is a ValueError (and nothing is written)."""
    text = path.read_text()
    for old, new in values.items():
        if text.count(f'"{old}"') != 1:
            raise ValueError(f"{old} not once in {path}")
        text = text.replace(f'"{old}"', f'"{new}"')
    path.write_text(text)


def read_collections(path: Path) -> tuple[dict[str, str], list[str]]:
    """An Ansible requirements.yml's collections: name -> pinned version, and the names that have no version."""
    text = path.read_text()
    pinned = dict(COLLECTION.findall(text))
    return pinned, [name for name in re.findall(r"^  - name: (\S+)", text, re.MULTILINE) if name not in pinned]


def write_collections(path: Path, values: dict[str, str]) -> None:
    """Write new versions into an Ansible requirements.yml: only the quoted version of each collection changes."""
    text = path.read_text()
    for name, version in values.items():
        text, found = re.subn(rf'^(  - name: {re.escape(name)}\n    version: ")[^"]*(")', lambda m, v=version: m[1] + v + m[2],
                              text, count=1, flags=re.MULTILINE)
        if not found:
            raise KeyError(f"{name} not in {path}")
    path.write_text(text)
