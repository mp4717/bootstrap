# shellcheck shell=bash
# The pinned versions of a versions.yml, read with plain bash (before Python or Ansible exist).
# Sourced by the scripts in bin/ (and by repos that build on the toolchain):  source <toolchain>/lib/pins.sh
# then  version="$(pin <name> <file>)"  (one line each in the file:  name: "version").
pin() {   # pin <name> <file>: its version
  [[ $# -eq 2 ]] || { echo 'Usage: pin <name> <file>' >&2; exit 2; }
  local v
  v="$(sed -n "s/^$1: *\"\([^\"]*\)\".*/\1/p" "$2")"
  [[ -n "$v" ]] || { echo "No pinned version '$1' in $2" >&2; exit 1; }
  echo "$v"
}
