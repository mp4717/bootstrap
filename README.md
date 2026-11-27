# toolchain

The minimum the repos that build on it need to run, for a user on macOS, Ubuntu or Fedora, at pinned versions:

- **uv**, from its official installer, checked against a pinned SHA-256
- **Python**, uv-managed, as `python` / `python3` in `~/.local/bin`
- **ansible-core**, in its own uv tool environment on that Python: no collections (a repo that needs
  some installs them itself, pinned) and no tools for working on the repos (ansible-lint: the
  machines repo's)
- `~/.local/bin` on the login shell's PATH (one line in its profile file, added once)

```bash
git clone https://github.com/mp4717/toolchain.git
toolchain/bin/setup-toolchain
```

Safe to run again: every step checks first and only acts when needed. Linux also gets `curl` and
`secret-tool` (the keyring) from the distribution, with sudo.

## Repos that build on it

They expect this repo next to their own clone, as `../toolchain`, clone it there when it is missing,
and run `bin/setup-toolchain` first. They read their uv and Python versions from `versions.yml`
here instead of pinning them again. They also use:

- `bin/vault-pass <repo> --vault-id <id>` (or `--store <id>`): their Ansible vault passwords in the
  OS keyring. Each repo has a one-line `vault-pass-client` that runs it with its name, for Ansible.
- `lib/pins.sh`: `pin <name> <file>` reads a pin of a versions.yml with plain bash.
- `src/toolchain/outdated.py`: the lookups (PyPI, GitHub, Ansible Galaxy) and the report of their own
  `*-outdated` commands.

## Changing a pin

`bin/toolchain-outdated` lists every pin (in `versions.yml` and `pyproject.toml`) and which are behind
their latest release. `bin/toolchain-update` writes the newer versions: into `versions.yml`,
with uv's installer checksum (one script for every platform), and into `pyproject.toml`, then runs
`uv lock`. It writes nothing if a lookup failed. Check with `git diff`, run `bin/setup-toolchain` and
`bin/toolchain-test`, commit, then run `bin/setup-toolchain` on the other machines.

## Development

```bash
bin/toolchain-test    # the tests (fake uv and shells; nothing is downloaded)
bin/toolchain-lint    # ruff
bin/toolchain-outdated   # pins behind their latest release; src/toolchain/outdated.py, also used by repos that build on this
bin/toolchain-update     # writes the newer versions into versions.yml and pyproject.toml
git config core.hooksPath githooks   # both before every commit
```
