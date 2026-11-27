"""Run the real bin/setup-toolchain against fake uv, Ansible and login shells; never downloads anything."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def run_toolchain(tmp_path):
    checkout = tmp_path / "toolchain"
    for name in ("bin/setup-toolchain", "lib/pins.sh", "versions.yml"):   # nothing else: the script needs no other repo
        dest = checkout / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, dest)
    versions = (checkout / "versions.yml").read_text()

    def pin(name):
        return re.search(rf'^{name}: "([^"]+)"', versions, re.MULTILINE).group(1)

    # uv's tool folder, with the Python of its ansible-core: answers the version question with the pins
    tools = tmp_path / "tools"
    python = tools / "ansible-core/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/bash\nprintf "%s\\n" "$TOOLCHAIN_TEST_PINNED"\n')
    python.chmod(0o755)

    home = tmp_path / "home"
    binaries = home / ".local/bin"
    binaries.mkdir(parents=True)
    for name, script in {
        "uv": ('case "$*" in "tool dir") echo "$TOOLCHAIN_TEST_TOOLS" ;; "--version") echo "uv $TOOLCHAIN_TEST_UV_VERSION" ;;'
               ' "python install "*|"tool install "*|"tool uninstall "*) echo "$*" >> "$TOOLCHAIN_TEST_UV_LOG" ;;'
               ' *) exit 9 ;; esac'),
        "uname": 'echo Darwin',
    }.items():
        path = binaries / name
        path.write_text("#!/bin/bash\n" + script + "\n")
        path.chmod(0o755)

    login_shell = tmp_path / "shells" / "zsh"   # setup-toolchain asks a login shell whether ~/.local/bin is searched
    login_shell.parent.mkdir()
    login_shell.write_text('#!/bin/bash\n[[ -e "$HOME/.found" ]]\n')   # runs with a clean environment
    login_shell.chmod(0o755)
    uv_log = tmp_path / "uv.log"

    def run(found=True, shell=None):
        uv_log.unlink(missing_ok=True)
        (home / ".found").unlink(missing_ok=True)
        if found:
            (home / ".found").touch()
        env = {
            **os.environ,
            "HOME": str(home),
            "USER": "someone",
            "SHELL": str(shell or login_shell),
            "TOOLCHAIN_TEST_TOOLS": str(tools),
            "TOOLCHAIN_TEST_UV_LOG": str(uv_log),
            "TOOLCHAIN_TEST_UV_VERSION": pin("bootstrap_uv"),
            "TOOLCHAIN_TEST_PINNED": " ".join(pin(key) for key in ("bootstrap_ansible_core", "python_version")),
        }
        result = subprocess.run(["/bin/bash", str(checkout / "bin/setup-toolchain")], cwd=tmp_path, env=env,
                                capture_output=True, text=True, check=False)
        run.uv = uv_log.read_text().splitlines() if uv_log.exists() else []
        return result

    run.home = home
    run.tools = tools
    run.python_version = pin("python_version")
    run.uv_version = pin("bootstrap_uv")
    run.checkout = checkout
    return run

