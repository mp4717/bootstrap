"""The toolchain's own pins, and where each is published; run by bin/toolchain-outdated (and -update) in the tests'
environment. The lookups and the report are the engine's (toolchain.engine), which the repos that build on the toolchain
run with a table like this one of their own.

  versions.yml     PyPI (uv's versions; ansible-core), uv (the Python builds it can install)
  pyproject.toml   PyPI (dependencies, the dev extra, the build backend)

An entry of versions.yml that looks like a version and isn't listed below is reported as not checked.
"""

import sys
from pathlib import Path

from toolchain import engine
from toolchain.pins import InstallerSha256, PyPI, Pyproject, UvPython, VersionsFile

SCRIPT = Path(__file__).resolve()
REPO = SCRIPT.parents[1]   # this repo; the tests pass a made-up one

FILES = [
    VersionsFile("versions.yml", {
        # uv: a program, installed by its own installer (one script for every platform); PyPI only lists its versions
        "uv_version": PyPI("uv", kind="astral.sh installer",
                           checksum=InstallerSha256("uv_installer_sha256", "https://astral.sh/uv/{version}/install.sh")),
        "python_version": UvPython(),
        "ansible_core_version": PyPI("ansible-core"),
    }),
    Pyproject("pyproject.toml"),
]


def main(argv: list[str] | None = None, repo: Path | None = None, **kw) -> int:
    return engine.main(argv, files=FILES, repo=repo or REPO, prog="toolchain-outdated",
                       update_prog="toolchain-update", source=str(SCRIPT.relative_to(REPO)), **kw)


if __name__ == "__main__":
    sys.exit(main())
