"""Run the real bin/setup-toolchain against fake uv, curl, Ansible and login shells; never downloads anything.

The script runs on a sandboxed PATH: the fakes, then links to just the host tools it needs (HOST_TOOLS)."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
# What setup-toolchain, the fake installer and the fakes call; whichever exist on this host
HOST_TOOLS = ("bash", "sh", "env", "sed", "awk", "grep", "mktemp", "rm", "cat", "mkdir", "chmod", "basename", "dirname",
              "readlink", "id", "shasum", "sha256sum")


def fake_uv(version):
    """A fake uv at that version: logs what it installs, knows its tool folder."""
    return ('#!/bin/bash\n'
            f'case "$*" in "tool dir") echo "$TOOLCHAIN_TEST_TOOLS" ;; "--version") echo "uv {version} (fake)" ;;'
            ' "python install "*|"tool install "*|"tool uninstall "*) echo "$*" >> "$TOOLCHAIN_TEST_UV_LOG" ;;'
            ' *) exit 9 ;; esac\n')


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
    own_uv = binaries / "uv"

    # The pinned uv installer (POSIX sh, as setup-toolchain runs it): logs that it ran, writes uv where it is told
    installer = tmp_path / "install.sh"
    installer.write_text('#!/bin/sh\n'
                         'echo "UV_NO_MODIFY_PATH=$UV_NO_MODIFY_PATH" >> "$TOOLCHAIN_TEST_INSTALLER_LOG"\n'
                         'dir="${UV_INSTALL_DIR:-${XDG_BIN_HOME:-$HOME/.local/bin}}"\n'   # where the real one installs
                         'mkdir -p "$dir"\n'
                         f"cat > \"$dir/uv\" <<'EOF'\n{fake_uv(pin('uv_version'))}EOF\n"
                         'chmod 755 "$dir/uv"\n')
    installer_sha256 = hashlib.sha256(installer.read_bytes()).hexdigest()
    versions = re.sub(r'^uv_installer_sha256: "[^"]*"', f'uv_installer_sha256: "{installer_sha256}"', versions,
                      flags=re.MULTILINE)
    (checkout / "versions.yml").write_text(versions)

    fakes = tmp_path / "fakes"   # first on PATH, ahead of the host tools
    fakes.mkdir()
    fakes_available = {}
    for name, script in {
        "uname": 'echo "$TOOLCHAIN_TEST_SYSTEM"',
        "curl": ('[[ "$1 $2 $#" == "-LsSf -o 4" ]] || exit 9\n'
                 'cat "$TOOLCHAIN_TEST_INSTALLER" > "$3"\necho "$4" >> "$TOOLCHAIN_TEST_CURL_LOG"'),
        # Package managers: only logged, never installing; sudo runs its arguments
        "apt-get": 'echo "apt-get $*" >> "$TOOLCHAIN_TEST_PACKAGE_LOG"',
        "dnf": 'echo "dnf $*" >> "$TOOLCHAIN_TEST_PACKAGE_LOG"',
        "sudo": 'exec "$@"',
    }.items():
        fakes_available[name] = script
    host = tmp_path / "host"
    host.mkdir()
    for name in HOST_TOOLS:
        if found := shutil.which(name):
            (host / name).symlink_to(found)
    elsewhere = tmp_path / "elsewhere"   # another uv's folder (Homebrew's, say)
    elsewhere.mkdir()

    login_shell = tmp_path / "shells" / "zsh"   # setup-toolchain asks a login shell whether ~/.local/bin is searched
    login_shell.parent.mkdir()
    login_shell.write_text('#!/bin/bash\n[[ -e "$HOME/.found" ]]\n')   # runs with a clean environment
    login_shell.chmod(0o755)
    fish = tmp_path / "shells" / "fish"   # a login shell setup-toolchain has no profile file for: its check fails
    fish.write_text("#!/bin/bash\nexit 1\n")
    fish.chmod(0o755)
    package_log = tmp_path / "packages.log"
    uv_log = tmp_path / "uv.log"
    curl_log = tmp_path / "curl.log"
    installer_log = tmp_path / "installer.log"

    def run(found=True, shell=None, uv="own", local_bin_on_path=False, extra_env=None, system="Darwin",
            package_managers=("apt-get", "dnf"), curl=True):
        """uv: own (~/.local/bin/uv at the pin), missing, old (another version there), elsewhere (in another folder
        on PATH, none of its own), shadowed (elsewhere too, after its own). local_bin_on_path: inherited PATH has it.
        extra_env: more of the user's environment. system: what uname says. package_managers: the fake ones present
        (apt-get, dnf). curl: whether the sandbox has one."""
        for log in (uv_log, curl_log, installer_log, package_log):
            log.unlink(missing_ok=True)
        for name, script in fakes_available.items():
            path = fakes / name
            path.unlink(missing_ok=True)
            if name in ("uname", "sudo") or (name == "curl" and curl) or name in package_managers:
                path.write_text("#!/bin/bash\n" + script + "\n")
                path.chmod(0o755)
        own_uv.unlink(missing_ok=True)
        (elsewhere / "uv").unlink(missing_ok=True)
        if uv in ("own", "old", "shadowed"):
            own_uv.write_text(fake_uv("0.0.1" if uv == "old" else pin("uv_version")))
            own_uv.chmod(0o755)
        if uv in ("elsewhere", "shadowed"):
            (elsewhere / "uv").write_text(fake_uv(pin("uv_version")))
            (elsewhere / "uv").chmod(0o755)
        (home / ".found").unlink(missing_ok=True)
        if found:
            (home / ".found").touch()
        path = [fakes, elsewhere, host]
        if local_bin_on_path:
            path.insert(0, binaries)
        env = {
            "PATH": os.pathsep.join(map(str, path)),
            "HOME": str(home),
            "TMPDIR": str(tmp_path),
            "USER": "someone",
            "SHELL": str(shell or login_shell),
            "TOOLCHAIN_TEST_SYSTEM": system,
            "TOOLCHAIN_TEST_PACKAGE_LOG": str(package_log),
            "TOOLCHAIN_TEST_TOOLS": str(tools),
            "TOOLCHAIN_TEST_UV_LOG": str(uv_log),
            "TOOLCHAIN_TEST_INSTALLER": str(installer),
            "TOOLCHAIN_TEST_INSTALLER_LOG": str(installer_log),
            "TOOLCHAIN_TEST_CURL_LOG": str(curl_log),
            "TOOLCHAIN_TEST_PINNED": " ".join(pin(key) for key in ("ansible_core_version", "python_version")),
            **(extra_env or {}),
        }
        result = subprocess.run(["/bin/bash", str(checkout / "bin/setup-toolchain")], cwd=tmp_path, env=env,
                                capture_output=True, text=True, check=False)
        run.uv, run.curl, run.installer, run.packages = (log.read_text().splitlines() if log.exists() else []
                                                         for log in (uv_log, curl_log, installer_log, package_log))
        return result

    run.home = home
    run.fish = fish
    run.own_uv = own_uv
    run.installer_sha256 = installer_sha256
    run.tools = tools
    run.python_version = pin("python_version")
    run.uv_version = pin("uv_version")
    run.checkout = checkout
    return run

