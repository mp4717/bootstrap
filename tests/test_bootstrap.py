import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

PATH_LINES = ('# Added by bootstrap: uv, Python and the tools they install live here\n'
              'export PATH="$HOME/.local/bin:$PATH"\n')


def test_runs_without_any_other_repo(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in run_bootstrap.checkout.iterdir()) == ["ansible", "bin", "lib", "versions.yml"]


def test_puts_the_pinned_python_on_path(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == [f"python install {run_bootstrap.python_version} --default --preview-features python-install-default"]


def test_says_which_uv_it_found(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"^✓ uv +{re.escape(run_bootstrap.uv_version)} +\S*/uv$", result.stdout, re.MULTILINE)


def test_keeps_a_python_already_pinned(run_bootstrap):
    run_bootstrap.install_python()
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == []
    assert re.search(rf"^✓ Python +{re.escape(run_bootstrap.python_version)} +~/\.local/bin/python3$", result.stdout, re.MULTILINE)


@pytest.mark.parametrize("command", ["python", "python3"])
@pytest.mark.parametrize("damage", ["missing", "wrong-version", "not-executable", "broken-link"])
def test_repairs_python_commands(run_bootstrap, command, damage):
    run_bootstrap.install_python()
    path = run_bootstrap.home / ".local/bin" / command
    if damage == "missing":
        path.unlink()
    elif damage == "wrong-version":
        path.write_text('#!/bin/bash\necho 3.13.0\n')
    elif damage == "not-executable":
        path.chmod(0o644)
    else:
        path.unlink()
        path.symlink_to(path.parent / "missing-python")
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run_bootstrap.uv) == 1 and run_bootstrap.uv[0].startswith("python install ")
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == []   # both names were repaired, so the next run needs no install


def test_stops_when_python_install_does_not_restore_both_commands(run_bootstrap):
    run_bootstrap.install_python()
    (run_bootstrap.home / ".local/bin/python").unlink()
    result = run_bootstrap(extra_env={"BOOTSTRAP_TEST_SKIP_PYTHON_INSTALL": "1"})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "must be available as python and python3" in result.stderr
    assert not re.search(r"^✓ Python", result.stdout, re.MULTILINE)


def test_says_where_ansible_is(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"^✓ Ansible +\S+ +~/\.local/bin/ansible  ansible-core$", result.stdout, re.MULTILINE)


@pytest.mark.parametrize("command", ["ansible", "ansible-playbook", "ansible-vault", "ansible-galaxy", "ansible-inventory"])
def test_repairs_missing_ansible_commands_even_when_the_environment_is_pinned(run_bootstrap, command):
    (run_bootstrap.home / ".local/bin" / command).unlink()
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv[-1].startswith("tool install --force ")
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == []


@pytest.mark.parametrize("damage", ["broken-link", "wrong-target", "not-executable", "fails"])
def test_repairs_broken_ansible_commands(run_bootstrap, damage, tmp_path):
    path = run_bootstrap.home / ".local/bin/ansible-playbook"
    if damage in ("broken-link", "wrong-target"):
        path.unlink()
        target = tmp_path / "other-ansible-playbook"
        if damage == "wrong-target":
            target.write_text("#!/bin/bash\nexit 0\n")
            target.chmod(0o755)
        path.symlink_to(target)
    elif damage == "not-executable":
        path.chmod(0o644)
    else:
        path.write_text("#!/bin/bash\nexit 1\n")
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv[-1].startswith("tool install --force ")
    assert path.samefile(run_bootstrap.tools / "ansible-core/bin/ansible-playbook")


def test_stops_when_ansible_install_does_not_restore_the_commands(run_bootstrap):
    (run_bootstrap.home / ".local/bin/ansible-playbook").unlink()
    result = run_bootstrap(extra_env={"BOOTSTRAP_TEST_SKIP_ANSIBLE_INSTALL": "1"})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "did not install as" in result.stderr and "ansible/uv.lock has it, with working commands in" in result.stderr
    assert not re.search(r"^✓ Ansible", result.stdout, re.MULTILINE)


def test_installs_ansible_core_as_locked_when_the_environment_differs(run_bootstrap):
    (run_bootstrap.tools / "ansible-core/bin/python").write_text("#!/bin/bash\nexit 1\n")   # not as the lock has it
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    pinned = re.search(r'"ansible-core==([^"]+)"', (REPO / "ansible/pyproject.toml").read_text())[1]
    install = re.fullmatch(rf"tool install --force --managed-python --python {re.escape(run_bootstrap.python_version)} "
                           rf"--constraints (\S+) ansible-core=={re.escape(pinned)}", run_bootstrap.uv[-1])
    assert install, run_bootstrap.uv
    assert re.search(rf"^✓ Ansible +{re.escape(pinned)} ", result.stdout, re.MULTILINE)


def _matches_lock(python: str, lock: Path, python_version: str) -> int:
    """bin/bootstrap's own check, run by `python`: 0 when its environment is exactly `lock`, on `python_version`."""
    script = subprocess.run(["bash", "-c", f"""eval "$(sed -n "/^matches_lock='/,/^'$/p" {REPO / 'bin/bootstrap'})"; """
                             'printf %s "$matches_lock"'], capture_output=True, text=True, check=True).stdout
    assert "canonicalize_name" in script
    return subprocess.run([python, "-I", "-c", script, python_version, str(lock)], check=False).returncode


def test_the_environment_matches_the_lock_only_when_every_package_does(tmp_path):
    # This test environment stands in for ansible-core's: it has packaging, as ansible-core's has
    import importlib.metadata as m
    import platform
    import sys
    have = sorted(f"{d.name}=={d.version}" for d in m.distributions())
    lock = tmp_path / "lock.txt"
    lock.write_text("\n".join(have) + "\n    # via something\nnot-for-us==1.0 ; sys_platform == 'nowhere'\n")
    assert _matches_lock(sys.executable, lock, platform.python_version()) == 0
    assert _matches_lock(sys.executable, lock, "3.0.0") == 1   # another Python
    lock.write_text("\n".join(have[1:]) + "\n")   # one package more than the lock has
    assert _matches_lock(sys.executable, lock, platform.python_version()) == 1
    name = have[0].split("==")[0]
    lock.write_text("\n".join([f"{name}==0.0.0.1", *have[1:]]) + "\n")   # one at another version
    assert _matches_lock(sys.executable, lock, platform.python_version()) == 1


def test_removes_the_whole_ansible_package_it_used_to_install(run_bootstrap):
    (run_bootstrap.tools / "ansible/bin").mkdir(parents=True)   # every collection and ansible-lint, as the uv tool "ansible"
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "tool uninstall ansible" in run_bootstrap.uv
    assert "→ Removing the ansible package (ansible-core replaces it)" in result.stdout


def test_adds_path_once(run_bootstrap):
    zprofile = run_bootstrap.home / ".zprofile"
    zprofile.write_text("# mine\n")
    for _ in range(2):
        result = run_bootstrap(found=False)
        assert result.returncode == 0, result.stdout + result.stderr
    assert zprofile.read_text() == "# mine\n" + PATH_LINES


def test_leaves_path_alone_when_found(run_bootstrap):
    result = run_bootstrap(found=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (run_bootstrap.home / ".zprofile").exists() and not (run_bootstrap.home / ".profile").exists()


def test_path_check_ignores_its_own_path_real_bash(run_bootstrap):
    # bootstrap puts ~/.local/bin on its own PATH; a new login shell doesn't have it. Real bash -l, clean home.
    result = run_bootstrap(found=False, shell="/bin/bash")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_bootstrap.home / ".profile").read_text() == PATH_LINES
    result = run_bootstrap(found=False, shell="/bin/bash")   # now the login shell searches it: nothing added
    assert (run_bootstrap.home / ".profile").read_text() == PATH_LINES


def test_bash_prefers_bash_profile(run_bootstrap):
    # bash -l reads ~/.bash_profile and then ignores ~/.profile (Fedora has one)
    (run_bootstrap.home / ".bash_profile").write_text("# distro default\n")
    (run_bootstrap.home / ".bash_login").write_text("# ignored\n")
    result = run_bootstrap(found=False, shell="/bin/bash")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_bootstrap.home / ".bash_profile").read_text() == "# distro default\n" + PATH_LINES
    assert (run_bootstrap.home / ".bash_login").read_text() == "# ignored\n"
    assert not (run_bootstrap.home / ".profile").exists()


def test_bash_uses_bash_login_before_profile(run_bootstrap):
    login = run_bootstrap.home / ".bash_login"
    profile = run_bootstrap.home / ".profile"
    login.write_text("# my login profile\n")
    profile.write_text("# ignored\n")
    for _ in range(2):
        result = run_bootstrap(found=False, shell="/bin/bash")
        assert result.returncode == 0, result.stdout + result.stderr
    assert login.read_text() == "# my login profile\n" + PATH_LINES
    assert profile.read_text() == "# ignored\n"
    assert not (run_bootstrap.home / ".bash_profile").exists()
    result = subprocess.run(["/bin/bash", "-lc", 'case ":$PATH:" in *":$HOME/.local/bin:"*) exit 0 ;; *) exit 1 ;; esac'],
                            env={"HOME": str(run_bootstrap.home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
                            check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_keeps_its_own_uv_at_the_pin(run_bootstrap):
    result = run_bootstrap(uv="own")
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.curl == [] and run_bootstrap.installer == []


def test_installs_uv_when_missing(run_bootstrap):
    result = run_bootstrap(uv="missing")
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.curl == [f"https://astral.sh/uv/{run_bootstrap.uv_version}/install.sh"]
    assert run_bootstrap.installer == ["UV_NO_MODIFY_PATH=1"]
    assert re.search(rf"^✓ uv +{re.escape(run_bootstrap.uv_version)} +~/\.local/bin/uv$", result.stdout, re.MULTILINE)


def test_moves_its_own_uv_to_the_pin(run_bootstrap):
    result = run_bootstrap(uv="old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.installer == ["UV_NO_MODIFY_PATH=1"]
    assert not any(line.startswith("self update") for line in run_bootstrap.uv)
    assert re.search(rf"^✓ uv +{re.escape(run_bootstrap.uv_version)} +~/\.local/bin/uv$", result.stdout, re.MULTILINE)


def test_refuses_an_installer_with_another_checksum(run_bootstrap):
    versions = run_bootstrap.checkout / "versions.yml"
    wrong = "0" * 64
    versions.write_text(versions.read_text().replace(run_bootstrap.installer_sha256, wrong))
    result = run_bootstrap(uv="missing")
    assert result.returncode == 1, result.stdout + result.stderr
    assert run_bootstrap.installer_sha256 in result.stderr and wrong in result.stderr
    assert "uv_installer_sha256" in result.stderr
    assert run_bootstrap.installer == [] and not run_bootstrap.own_uv.exists()


def test_stops_at_a_uv_elsewhere(run_bootstrap):
    result = run_bootstrap(uv="elsewhere")
    assert result.returncode == 1, result.stdout + result.stderr
    assert str(run_bootstrap.home.parent / "elsewhere/uv") in result.stderr
    assert "remove it (brew uninstall uv, or your package manager), then run bootstrap again" in result.stderr
    assert run_bootstrap.curl == [] and run_bootstrap.installer == [] and not run_bootstrap.own_uv.exists()


def test_stops_at_a_shadowed_uv_elsewhere(run_bootstrap):
    result = run_bootstrap(uv="shadowed")   # the user's own login shell may put it first
    assert result.returncode == 1, result.stdout + result.stderr
    assert str(run_bootstrap.home.parent / "elsewhere/uv") in result.stderr
    assert "remove it (brew uninstall uv, or your package manager), then run bootstrap again" in result.stderr
    assert run_bootstrap.curl == [] and run_bootstrap.installer == [] and run_bootstrap.uv == []


def test_own_uv_twice_on_path_is_not_another(run_bootstrap):
    result = run_bootstrap(uv="own", local_bin_on_path=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_stops_when_the_installer_puts_no_uv_there(run_bootstrap, tmp_path):
    installer = tmp_path / "writes-nothing.sh"
    installer.write_text("#!/bin/sh\n")
    versions = run_bootstrap.checkout / "versions.yml"
    versions.write_text(versions.read_text().replace(run_bootstrap.installer_sha256,
                                                     hashlib.sha256(installer.read_bytes()).hexdigest()))
    result = run_bootstrap(uv="missing", extra_env={"BOOTSTRAP_TEST_INSTALLER": str(installer)})
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"The uv installer did not put uv {run_bootstrap.uv_version} at {run_bootstrap.own_uv}" in result.stderr


def test_own_uv_through_a_symlinked_folder_is_not_another(run_bootstrap, tmp_path):
    linked = tmp_path / "linked-bin"   # a PATH entry that is ~/.local/bin by another name
    linked.symlink_to(run_bootstrap.own_uv.parent)
    path = os.pathsep.join(str(tmp_path / name) for name in ("linked-bin", "fakes", "elsewhere", "host"))
    result = run_bootstrap(uv="own", extra_env={"PATH": path})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Another uv" not in result.stderr


def test_installs_uv_in_its_own_folder_whatever_the_environment_says(run_bootstrap):
    other = run_bootstrap.home / "other-bin"
    result = run_bootstrap(uv="missing", extra_env={"XDG_BIN_HOME": str(other), "UV_INSTALL_DIR": str(other)})
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.own_uv.exists() and not other.exists()


def test_other_login_shell_gets_the_line_printed(run_bootstrap):
    result = run_bootstrap(found=False, shell=run_bootstrap.fish)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Add this line to your login shell\'s profile: export PATH="$HOME/.local/bin:$PATH"' in result.stdout
    assert not (run_bootstrap.home / ".profile").exists() and not (run_bootstrap.home / ".zprofile").exists()


def test_pin_needs_a_file():
    result = subprocess.run(["bash", "-c", f'source "{REPO}/lib/pins.sh"; pin uv_version'], capture_output=True, text=True,
                            check=False)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Usage: pin <name> <file>" in result.stderr
