# The pinned versions of a versions.yml, read with plain bash (before Python or Ansible exist).
# Sourced by the scripts in bin/ (and by repos that build on the toolchain):  source <toolchain>/lib/pins.sh
# then  version="$(pin <name>)"  from $repo/versions.yml, or  "$(pin <name> <file>)"  from another one.
pin() {   # pin <name> [<file>]: its version (one line each:  name: "version")
  local file="${2:-$repo/versions.yml}" v
  v="$(sed -n "s/^$1: *\"\([^\"]*\)\".*/\1/p" "$file")"
  [[ -n "$v" ]] || { echo "No pinned version '$1' in $file" >&2; exit 1; }
  echo "$v"
}
