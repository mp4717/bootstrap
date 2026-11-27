import re

PATH_LINES = ('# Added by setup-toolchain: uv, Python and the tools they install live here\n'
              'export PATH="$HOME/.local/bin:$PATH"\n')


def test_runs_without_any_other_repo(run_toolchain):
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in run_toolchain.checkout.iterdir()) == ["bin", "lib", "versions.yml"]


def test_puts_the_pinned_python_on_path(run_toolchain):
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_toolchain.uv == [f"python install {run_toolchain.python_version} --default --preview-features python-install-default"]


def test_says_which_uv_it_found(run_toolchain):
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"^✓ uv +{re.escape(run_toolchain.uv_version)} +\S*/uv$", result.stdout, re.MULTILINE)


def test_keeps_a_python_already_pinned(run_toolchain):
    python3 = run_toolchain.home / ".local/bin/python3"
    python3.write_text(f'#!/bin/bash\necho {run_toolchain.python_version}\n')
    python3.chmod(0o755)
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_toolchain.uv == []
    assert re.search(rf"^✓ Python +{re.escape(run_toolchain.python_version)} +~/\.local/bin/python3$", result.stdout, re.MULTILINE)


def test_says_where_ansible_is(run_toolchain):
    ansible = run_toolchain.home / ".local/bin/ansible"
    ansible.write_text("#!/bin/bash\n")
    ansible.chmod(0o755)
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"^✓ Ansible +\S+ +~/\.local/bin/ansible  ansible-core$", result.stdout, re.MULTILINE)


def test_installs_only_ansible_core_when_another_is_found(run_toolchain):
    (run_toolchain.tools / "ansible-core/bin/python").write_text("#!/bin/bash\necho 2.0.0 3.13.0\n")
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    pinned = re.search(r'^bootstrap_ansible_core: "([^"]+)"', (run_toolchain.checkout / "versions.yml").read_text(), re.MULTILINE)[1]
    assert run_toolchain.uv[-1] == (f"tool install --force --managed-python --python {run_toolchain.python_version} "
                                    f"ansible-core=={pinned}")


def test_removes_the_whole_ansible_package_it_used_to_install(run_toolchain):
    (run_toolchain.tools / "ansible/bin").mkdir(parents=True)   # every collection and ansible-lint, as the uv tool "ansible"
    result = run_toolchain()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "tool uninstall ansible" in run_toolchain.uv
    assert "→ Removing the ansible package (ansible-core replaces it)" in result.stdout


def test_adds_path_once(run_toolchain):
    zprofile = run_toolchain.home / ".zprofile"
    zprofile.write_text("# mine\n")
    for _ in range(2):
        result = run_toolchain(found=False)
        assert result.returncode == 0, result.stdout + result.stderr
    assert zprofile.read_text() == "# mine\n" + PATH_LINES


def test_leaves_path_alone_when_found(run_toolchain):
    result = run_toolchain(found=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (run_toolchain.home / ".zprofile").exists() and not (run_toolchain.home / ".profile").exists()


def test_path_check_ignores_its_own_path_real_bash(run_toolchain):
    # setup-toolchain puts ~/.local/bin on its own PATH; a new login shell doesn't have it. Real bash -l, clean home.
    result = run_toolchain(found=False, shell="/bin/bash")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_toolchain.home / ".profile").read_text() == PATH_LINES
    result = run_toolchain(found=False, shell="/bin/bash")   # now the login shell searches it: nothing added
    assert (run_toolchain.home / ".profile").read_text() == PATH_LINES


def test_bash_prefers_bash_profile(run_toolchain):
    # bash -l reads ~/.bash_profile and then ignores ~/.profile (Fedora has one)
    (run_toolchain.home / ".bash_profile").write_text("# distro default\n")
    result = run_toolchain(found=False, shell="/bin/bash")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_toolchain.home / ".bash_profile").read_text() == "# distro default\n" + PATH_LINES
    assert not (run_toolchain.home / ".profile").exists()
