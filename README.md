# bootstrap

The base tools that the repos building on it (machines, backup) need, at pinned versions, for the
user who runs it, on macOS, Ubuntu or Fedora:

- **uv**, as `~/.local/bin/uv`, from its official installer checked against a pinned SHA-256: the
  only uv (another one on PATH, Homebrew's say, stops it until removed); a new pin installs it again
- **Python**, uv-managed, as `python` / `python3` in `~/.local/bin`
- **ansible-core**, in its own uv tool environment on that Python, with exactly the versions of
  `ansible/uv.lock` (every package it depends on too): no collections (a repo that needs some
  installs them itself, pinned) and no tools for working on the repos. ansible-lint is locked in the
  same file, so lint and playbooks run on the same packages; `bin/ansible-lint` runs it from there
- `~/.local/bin` on the login shell's PATH (one line in its profile file, added once)

## Set up

Clone it into the folder that holds (or will hold) the other repos, side by side: they find it as
`../bootstrap`. Any folder works (`~/Infra` on the Mac, `/infra` on Fedora); here, `~/Infra`.

```bash
git clone https://github.com/mp4717/bootstrap.git ~/Infra/bootstrap
~/Infra/bootstrap/bin/bootstrap
```

Safe to run again: every step checks first and only acts when needed. Linux also gets `curl` and
`secret-tool` (the keyring) from the distribution, with sudo. Open a new terminal afterwards if it
added `~/.local/bin` to your PATH.

## Update

Nothing else pulls or runs this repo, so update it by hand, on each machine:

```bash
git -C ~/Infra/bootstrap pull --ff-only && ~/Infra/bootstrap/bin/bootstrap
```

## Repos that build on it

They expect this repo next to their own clone, as `../bootstrap`, cloned and set up (`bin/bootstrap`)
on its own beforehand: they never clone, pull or run it, and stop with a hint when it is missing.
They read their uv and Python versions from `versions.yml` here instead of pinning them again. They
also use:

- `bin/ansible-lint`: ansible-lint from the lint group of `ansible/uv.lock`, never installed (uv keeps
  its environment in `~/.cache/bootstrap/ansible-lint`); their `*-lint` commands run it.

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

`bin/bootstrap-outdated` lists every pin (in `versions.yml`, `ansible/pyproject.toml` and `pyproject.toml`;
where each is published: `bin/bootstrap-outdated.py`) and which are behind their latest release.
`bin/bootstrap-update` writes the newer versions: into `versions.yml`, with uv's installer checksum (one
script for every platform), and into both `pyproject.toml` files, then runs `uv lock` for each; `bin/bootstrap-update <pin> ...` writes only the pins named (as in the
Pin column). It writes nothing if a lookup or a write failed. Check with `git diff`,
run `bin/bootstrap` and `bin/bootstrap-test`, then commit and push. Then [update](#update) every
other machine, and tell the friends who use the backup repo to do the same (its `backup-pull`
leaves bootstrap alone).

## Development

```bash
bin/bootstrap-test                   # the tests (fake uv and shells; nothing is downloaded)
bin/bootstrap-lint                   # ruff
bin/bootstrap-outdated               # pins behind their latest release: bin/bootstrap-outdated.py's table, pins.engine's report
bin/bootstrap-update                 # writes the newer versions into versions.yml and both pyproject.toml files
bin/bootstrap-update uv              # only the pins named (as in the Pin column), each with its checksum
git config core.hooksPath githooks   # once: the tests and lint before every commit
```
