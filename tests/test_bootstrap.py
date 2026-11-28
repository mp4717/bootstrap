import hashlib
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

PATH_LINES = ('# Added by bootstrap: uv, Python and the tools they install live here\n'
              'export PATH="$HOME/.local/bin:$PATH"\n')


def test_runs_without_any_other_repo(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in run_bootstrap.checkout.iterdir()) == ["bin", "lib", "versions.yml"]


def test_puts_the_pinned_python_on_path(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == [f"python install {run_bootstrap.python_version} --default --preview-features python-install-default"]


def test_says_which_uv_it_found(run_bootstrap):
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"^✓ uv +{re.escape(run_bootstrap.uv_version)} +\S*/uv$", result.stdout, re.MULTILINE)


def test_keeps_a_python_already_pinned(run_bootstrap):
    python3 = run_bootstrap.home / ".local/bin/python3"
    python3.write_text(f'#!/bin/bash\necho {run_bootstrap.python_version}\n')
    python3.chmod(0o755)
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_bootstrap.uv == []
    assert re.search(rf"^✓ Python +{re.escape(run_bootstrap.python_version)} +~/\.local/bin/python3$", result.stdout, re.MULTILINE)


def test_says_where_ansible_is(run_bootstrap):
    ansible = run_bootstrap.home / ".local/bin/ansible"
    ansible.write_text("#!/bin/bash\n")
    ansible.chmod(0o755)
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"^✓ Ansible +\S+ +~/\.local/bin/ansible  ansible-core$", result.stdout, re.MULTILINE)


def test_installs_only_ansible_core_when_another_is_found(run_bootstrap):
    (run_bootstrap.tools / "ansible-core/bin/python").write_text("#!/bin/bash\necho 2.0.0 3.13.0\n")
    result = run_bootstrap()
    assert result.returncode == 0, result.stdout + result.stderr
    pinned = re.search(r'^ansible_core_version: "([^"]+)"', (run_bootstrap.checkout / "versions.yml").read_text(), re.MULTILINE)[1]
    assert run_bootstrap.uv[-1] == (f"tool install --force --managed-python --python {run_bootstrap.python_version} "
                                    f"ansible-core=={pinned}")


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
    result = run_bootstrap(found=False, shell="/bin/bash")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_bootstrap.home / ".bash_profile").read_text() == "# distro default\n" + PATH_LINES
    assert not (run_bootstrap.home / ".profile").exists()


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
