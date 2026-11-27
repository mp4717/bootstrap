# toolchain

The base tools for a user on macOS, Ubuntu or Fedora, at pinned versions:

- **uv**, from its official installer, checked against a pinned SHA-256
- **Python**, uv-managed, as `python` / `python3` in `~/.local/bin`
- **Ansible**, with ansible-core and ansible-lint, in their own uv tool environment on that Python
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
here instead of pinning them again.

## Changing a pin

`bin/toolchain-outdated` lists the pins that are behind their latest release (in `versions.yml` and
`pyproject.toml`), and for a new uv prints its installer's SHA-256 line to paste. Edit `versions.yml`
(one `name: "version"` per line); by hand, the checksum is:

```bash
curl -LsSf https://astral.sh/uv/<version>/install.sh | shasum -a 256
```

Then run `bin/setup-toolchain` on each machine.

## Development

```bash
bin/toolchain-test    # the tests (fake uv and shells; nothing is downloaded)
bin/toolchain-lint    # ruff
bin/toolchain-outdated   # pins behind their latest release; lib/outdated.py, also used by repos that build on this
git config core.hooksPath githooks   # both before every commit
```
