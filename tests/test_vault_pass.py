"""bin/vault-pass against a fake keyring (security / secret-tool); never touches the real one."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

VAULT_PASS = Path(__file__).resolve().parents[1] / "bin/vault-pass"


@pytest.fixture
def fakes(tmp_path):
    """A folder ahead on PATH for fake commands: fakes(name, script)."""
    folder = tmp_path / "bin"
    folder.mkdir()

    def add(name, script):
        (folder / name).write_text(script)
        (folder / name).chmod(0o755)

    add.folder = folder
    return add


def vault_pass(fakes, *args):
    return subprocess.run(["/bin/bash", str(VAULT_PASS), *args], env={**os.environ, "PATH": f"{fakes.folder}:{os.environ['PATH']}"},
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)


def test_store_on_macos_lets_security_ask(fakes, tmp_path):
    # security reads the password from the terminal itself (a pipe into it is ignored there): it asks,
    # twice, and the password is never in an argument (ps) or a pipe
    log = tmp_path / "security.json"
    fakes("uname", "#!/bin/bash\necho Darwin\n")
    fakes("security", f'#!{sys.executable}\nimport json, sys\nopen({str(log)!r}, "w").write(json.dumps(sys.argv[1:]))\n')
    result = vault_pass(fakes, "backup", "--store", "anna")
    assert result.returncode == 0, result.stderr
    assert json.loads(log.read_text()) == ["add-generic-password", "-U", "-a", "anna", "-s", "backup-ansible-vault",
                                           "-l", "backup Ansible vault (anna)", "-w"]
    assert "Paste the password of vault 'anna' from Proton Pass, twice" in result.stderr


def test_each_repo_has_its_own_keyring_entries(fakes):
    fakes("uname", "#!/bin/bash\necho Linux\n")
    fakes("secret-tool", '#!/bin/bash\n[[ "$*" == "lookup service machines-ansible-vault account machines" ]] && echo s3cret\n')
    assert vault_pass(fakes, "machines", "--vault-id", "machines").stdout == "s3cret\n"
    assert vault_pass(fakes, "backup", "--vault-id", "machines").returncode != 0


def test_lookup_treats_an_empty_entry_as_missing(fakes):
    # an empty keyring entry would otherwise count as found: setup-backup would never offer --store again
    fakes("uname", "#!/bin/bash\necho Darwin\n")
    fakes("security", "#!/bin/bash\necho\n")
    result = vault_pass(fakes, "backup", "--vault-id", "anna")
    assert result.returncode != 0
    assert result.stderr.startswith("No vault password for 'anna' in the keyring"), result.stderr
    fakes("security", "#!/bin/bash\necho s3cret\n")
    result = vault_pass(fakes, "backup", "--vault-id", "anna")
    assert (result.returncode, result.stdout, result.stderr) == (0, "s3cret\n", "")


@pytest.mark.parametrize("args", [(), ("backup",), ("backup", "--vault-id"), ("backup", "--other", "anna"), ("", "--store", "anna")])
def test_usage(fakes, args):
    result = vault_pass(fakes, *args)
    assert result.returncode == 2 and result.stderr.startswith("Usage: vault-pass")
