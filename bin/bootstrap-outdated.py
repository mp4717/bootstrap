"""Bootstrap's own pins, and where each is published; run by bin/bootstrap-outdated (and -update) in the tests'
environment. The lookups and the report are the engine's (pins.engine), which the repos that build on bootstrap
run with a table like this one of their own.

  versions.yml             PyPI (uv's versions), uv (the Python builds it can install)
  ansible/pyproject.toml   PyPI (ansible-core and what it needs, the lint group: ansible-lint); then uv lock
  pyproject.toml           PyPI (dependencies, the dev extra); the build backend follows uv_version

An entry of versions.yml that looks like a version and isn't listed below is reported as not checked.
"""

import sys
from pathlib import Path

from pins import engine
from pins.sources import InstallerSha256, PyPI, Pyproject, UvPython, VersionsFile

SCRIPT = Path(__file__).resolve()
REPO = SCRIPT.parents[1]   # this repo; the tests pass a made-up one

FILES = [
    VersionsFile("versions.yml", {
        # uv: a program, installed by its own installer (one script for every platform); PyPI only lists its versions
        "uv_version": PyPI("uv", kind="astral.sh installer",
                           checksum=InstallerSha256("uv_installer_sha256", "https://astral.sh/uv/{version}/install.sh")),
        "python_version": UvPython(),
    }),
    Pyproject("ansible/pyproject.toml"),   # the Ansible toolchain: no build backend
    Pyproject("pyproject.toml", uv_from="versions.yml"),   # after versions.yml: uv_build moves with uv
]


def main(argv: list[str] | None = None, repo: Path | None = None, **kw) -> int:
    return engine.main(argv, files=FILES, repo=repo or REPO, prog="bootstrap-outdated",
                       update_prog="bootstrap-update",
                       install="bootstrap (then commit, push, and run it on the other machines)", source=str(SCRIPT.relative_to(REPO)), **kw)


if __name__ == "__main__":
    sys.exit(main())
