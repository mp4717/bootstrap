# bootstrap

The minimum the repos that build on it need to run, for a user on macOS, Ubuntu or Fedora, at pinned versions:

- **uv**, as `~/.local/bin/uv`, from its official installer checked against a pinned SHA-256: the
  only uv (another one on PATH, Homebrew's say, stops it until removed); a new pin installs it again
- **Python**, uv-managed, as `python` / `python3` in `~/.local/bin`
- **ansible-core**, in its own uv tool environment on that Python: no collections (a repo that needs
  some installs them itself, pinned) and no tools for working on the repos (ansible-lint: the
  machines repo's)
- `~/.local/bin` on the login shell's PATH (one line in its profile file, added once)

```bash
git clone https://github.com/mp4717/bootstrap.git
bootstrap/bin/bootstrap
```

Safe to run again: every step checks first and only acts when needed. Linux also gets `curl` and
`secret-tool` (the keyring) from the distribution, with sudo.

## Repos that build on it

They expect this repo next to their own clone, as `../bootstrap`, cloned and set up (`bin/bootstrap`)
on its own beforehand: they never clone, pull or run it, and stop with a hint when it is missing.
They read their uv and Python versions from `versions.yml` here instead of pinning them again. They
also use:

- `bin/vault-pass <repo> --vault-id <id>` (or `--store <id>`): their Ansible vault passwords in the
  OS keyring. Each repo has a one-line `vault-pass-client` that runs it with its name, for Ansible.
- `lib/pins.sh`: `pin <name> <file>` reads a pin of a versions.yml with plain bash.
- the `pins` package (`src/pins`): the engine of their own `*-outdated` commands. `sources` is what a
  repo declares as data (the files that hold its pins, where each is published, and where a pin's new
  checksums come from: an installer's URL, or its GitHub release's checksum file or asset digests),
  `releases` looks the releases up (PyPI, GitHub, the Pythons uv can install, Ansible Galaxy), `files`
  reads and writes `versions.yml`, `pyproject.toml` and `requirements.yml`, `report` prints the tables,
  and `engine` runs them (`engine.main`).

Each repo follows one pattern: a `bin/<repo>-outdated.py` holding its table of pins, which calls
`engine.main`, run by `bin/<repo>-outdated` (and `<repo>-update`). `bin/bootstrap-outdated.py` is this
repo's own.

## Changing a pin

`bin/bootstrap-outdated` lists every pin (in `versions.yml` and `pyproject.toml`; where each is published:
`bin/bootstrap-outdated.py`) and which are behind their latest release. `bin/bootstrap-update` writes the
newer versions: into `versions.yml`, with uv's installer checksum (one script for every platform), and
into `pyproject.toml`, then runs `uv lock`; `bin/bootstrap-update <pin> ...` writes only the pins named (as in the
Pin column). It writes nothing if a lookup or a write failed. Check with `git diff`,
run `bin/bootstrap` and `bin/bootstrap-test`, commit, then run `bin/bootstrap` on the other
machines.

## Development

```bash
bin/bootstrap-test    # the tests (fake uv and shells; nothing is downloaded)
bin/bootstrap-lint    # ruff
bin/bootstrap-outdated   # pins behind their latest release: bin/bootstrap-outdated.py's table, pins.engine's report
bin/bootstrap-update     # writes the newer versions into versions.yml and pyproject.toml
bin/bootstrap-update uv  # only the pins named (as in the Pin column), each with its checksum
git config core.hooksPath githooks   # both before every commit
```
