"""Run the real bin/bootstrap against fake uv, curl, Ansible and login shells; never downloads anything.

The script runs on a sandboxed PATH: the fakes, then links to just the host tools it needs (HOST_TOOLS). The fake uv hands
`uv export` to the real one, which only reads ansible/uv.lock: the script gets the real lock's versions."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
# What bootstrap, the fake installer and the fakes call; whichever exist on this host
HOST_TOOLS = ("bash", "sh", "env", "sed", "awk", "grep", "mktemp", "rm", "cat", "mkdir", "chmod", "basename", "dirname",
              "readlink", "id", "shasum", "sha256sum", "cp", "ln")
ANSIBLE_COMMANDS = ("ansible", "ansible-playbook", "ansible-vault", "ansible-galaxy", "ansible-inventory")


def fake_uv(version):
    """A fake uv at that version: logs what it installs, knows its tool folder."""
    return f'''#!/bin/bash
set -eu
case "$*" in
  "tool dir") echo "$BOOTSTRAP_TEST_TOOLS" ;;
  "--version") echo "uv {version} (fake)" ;;
  "python install "*)
    echo "$*" >> "$BOOTSTRAP_TEST_UV_LOG"
    [[ "${{BOOTSTRAP_TEST_SKIP_PYTHON_INSTALL:-0}}" == 0 ]] || exit 0
    for command in python python3; do
      rm -f "$HOME/.local/bin/$command"
      cp "$BOOTSTRAP_TEST_PYTHON_STUB" "$HOME/.local/bin/$command"
    done ;;
  "tool install "*)
    echo "$*" >> "$BOOTSTRAP_TEST_UV_LOG"
    [[ "${{BOOTSTRAP_TEST_SKIP_ANSIBLE_INSTALL:-0}}" == 0 ]] || exit 0
    cp "$BOOTSTRAP_TEST_ANSIBLE_PYTHON_STUB" "$BOOTSTRAP_TEST_TOOLS/ansible-core/bin/python"
    for command in {' '.join(ANSIBLE_COMMANDS)}; do
      cp "$BOOTSTRAP_TEST_ANSIBLE_COMMAND_STUB" "$BOOTSTRAP_TEST_TOOLS/ansible-core/bin/$command"
      chmod 755 "$BOOTSTRAP_TEST_TOOLS/ansible-core/bin/$command"
      ln -sf "$BOOTSTRAP_TEST_TOOLS/ansible-core/bin/$command" "$HOME/.local/bin/$command"
    done ;;
  "tool uninstall "*) echo "$*" >> "$BOOTSTRAP_TEST_UV_LOG" ;;
  "export "*) exec "$BOOTSTRAP_TEST_REAL_UV" "$@" ;;
  *) exit 9 ;;
esac
'''


@pytest.fixture
def run_bootstrap(tmp_path):
    checkout = tmp_path / "bootstrap"
    for name in ("bin/bootstrap", "lib/pins.sh", "versions.yml", "ansible/pyproject.toml", "ansible/uv.lock"):   # no other repo
        dest = checkout / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, dest)
    versions = (checkout / "versions.yml").read_text()

    def pin(name):
        return re.search(rf'^{name}: "([^"]+)"', versions, re.MULTILINE).group(1)

    # The fake installers copy these into place, so post-install checks exercise what they changed.
    def stub(name, script):
        path = tmp_path / name
        path.write_text("#!/bin/bash\n" + script + "\n")
        path.chmod(0o755)
        return path

    python_stub = stub("python-stub", 'printf "%s\\n" "$BOOTSTRAP_TEST_PYTHON_VERSION"')
    # The environment's Python as bootstrap asks it: whether it matches the lock (it does, as the fake uv installs it)
    ansible_python_stub = stub("ansible-python-stub", '[[ "$1 $2" == "-I -c" ]]')
    ansible_command_stub = stub("ansible-command-stub", '[[ "$*" == --version ]]')

    # uv's tool folder, with its Python and the commands linked into ~/.local/bin
    tools = tmp_path / "tools"
    python = tools / "ansible-core/bin/python"
    python.parent.mkdir(parents=True)
    shutil.copy2(ansible_python_stub, python)

    home = tmp_path / "home"
    binaries = home / ".local/bin"
    binaries.mkdir(parents=True)
    own_uv = binaries / "uv"
    for name in ANSIBLE_COMMANDS:
        shutil.copy2(ansible_command_stub, python.parent / name)
        (binaries / name).symlink_to(python.parent / name)

    def install_python():
        for name in ("python", "python3"):
            shutil.copy2(python_stub, binaries / name)

    # The pinned uv installer (POSIX sh, as bootstrap runs it): logs that it ran, writes uv where it is told
    installer = tmp_path / "install.sh"
    installer.write_text('#!/bin/sh\n'
                         'echo "UV_NO_MODIFY_PATH=$UV_NO_MODIFY_PATH" >> "$BOOTSTRAP_TEST_INSTALLER_LOG"\n'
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
    for name, script in {
        "uname": 'echo Darwin',
        "curl": ('[[ "$1 $2 $#" == "-LsSf -o 4" ]] || exit 9\n'
                 'cat "$BOOTSTRAP_TEST_INSTALLER" > "$3"\necho "$4" >> "$BOOTSTRAP_TEST_CURL_LOG"'),
    }.items():
        path = fakes / name
        path.write_text("#!/bin/bash\n" + script + "\n")
        path.chmod(0o755)
    host = tmp_path / "host"
    host.mkdir()
    for name in HOST_TOOLS:
        if found := shutil.which(name):
            (host / name).symlink_to(found)
    elsewhere = tmp_path / "elsewhere"   # another uv's folder (Homebrew's, say)
    elsewhere.mkdir()

    login_shell = tmp_path / "shells" / "zsh"   # bootstrap asks a login shell whether ~/.local/bin is searched
    login_shell.parent.mkdir()
    login_shell.write_text('#!/bin/bash\n[[ -e "$HOME/.found" ]]\n')   # runs with a clean environment
    login_shell.chmod(0o755)
    fish = tmp_path / "shells" / "fish"   # a login shell bootstrap has no profile file for: its check fails
    fish.write_text("#!/bin/bash\nexit 1\n")
    fish.chmod(0o755)
    uv_log = tmp_path / "uv.log"
    real_uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
    curl_log = tmp_path / "curl.log"
    installer_log = tmp_path / "installer.log"

    def run(found=True, shell=None, uv="own", local_bin_on_path=False, extra_env=None):
        """uv: own (~/.local/bin/uv at the pin), missing, old (another version there), elsewhere (in another folder
        on PATH, none of its own), shadowed (elsewhere too, after its own). local_bin_on_path: inherited PATH has it.
        extra_env: more of the user's environment."""
        for log in (uv_log, curl_log, installer_log):
            log.unlink(missing_ok=True)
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
            "BOOTSTRAP_TEST_TOOLS": str(tools),
            "BOOTSTRAP_TEST_UV_LOG": str(uv_log),
            "BOOTSTRAP_TEST_INSTALLER": str(installer),
            "BOOTSTRAP_TEST_INSTALLER_LOG": str(installer_log),
            "BOOTSTRAP_TEST_CURL_LOG": str(curl_log),
            "BOOTSTRAP_TEST_REAL_UV": real_uv,
            "BOOTSTRAP_TEST_PYTHON_VERSION": pin("python_version"),
            "BOOTSTRAP_TEST_PYTHON_STUB": str(python_stub),
            "BOOTSTRAP_TEST_ANSIBLE_PYTHON_STUB": str(ansible_python_stub),
            "BOOTSTRAP_TEST_ANSIBLE_COMMAND_STUB": str(ansible_command_stub),
            **(extra_env or {}),
        }
        result = subprocess.run(["/bin/bash", str(checkout / "bin/bootstrap")], cwd=tmp_path, env=env,
                                capture_output=True, text=True, check=False)
        run.uv, run.curl, run.installer = (log.read_text().splitlines() if log.exists() else []
                                           for log in (uv_log, curl_log, installer_log))
        return result

    run.home = home
    run.fish = fish
    run.own_uv = own_uv
    run.installer_sha256 = installer_sha256
    run.tools = tools
    run.install_python = install_python
    run.python_version = pin("python_version")
    run.uv_version = pin("uv_version")
    run.checkout = checkout
    return run

