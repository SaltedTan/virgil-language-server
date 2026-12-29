#!/usr/bin/env bash
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
#
# Smoke-test a release archive from scripts/package-release.sh. The archive is
# extracted in a new temporary directory, outside the checkout, and run from
# there with an empty environment: its files and their checksums must match
# the manifest, --version must report the manifest's version and Virgil
# revision, and the analyze command, which needs the worker, must verify one
# program and report the errors in another. The working program is also checked
# through a symlink as docs/releasing.md installs it. With no client root, the
# bundled virgil/ must serve both a lib/util project and an x86-64-linux target
# project, whose runtime sources it holds. For a JVM archive, the
# jars must match the manifest too, and its bundled Java runtime must run and
# report the pinned Temurin version; the archive's platform must be the host's.
# Usage: smoke-test-release.sh <archive>
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

ARCHIVE=${1:?usage: smoke-test-release.sh <archive>}
ARCHIVE=$(cd "$(dirname "$ARCHIVE")" && pwd)/$(basename "$ARCHIVE")
name=$(basename "$ARCHIVE" .tar.gz)
TMP=$(mktemp -d) || exit 1
# Executable discovery resolves symlinks (e.g. /var to /private/var on macOS).
TMP=$(CDPATH= cd -- "$TMP" && pwd -P) || exit 1
trap 'find "$TMP" -type d -exec chmod u+rwx {} \;; rm -rf "$TMP"' EXIT

pass=0
fail=0

check() {
    local what=$1
    shift
    if "$@" > "$TMP/out" 2>&1; then
        pass=$((pass + 1))
    else
        fail=$((fail + 1))
        echo "FAIL: $what"
        sed 's/^/  | /' "$TMP/out"
    fi
}

sha256() {
    if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

# manifest <key> [<subkey>]: prints a manifest value, with null as "null".
manifest() {
    python3 -c 'import json, sys
v = json.load(open(sys.argv[1]))
for k in sys.argv[2:]: v = v[k]
print("null" if v is None else json.dumps(v) if isinstance(v, bool) else v)' "$DIR/manifest.json" "$@"
}

# Runs the extracted server in the work directory with an empty environment.
# PATH holds only the symlinked bin directory and the system's.
run() {
    (cd "$TMP/work" && env -i PATH="$TMP/bin:/usr/bin:/bin" "$@")
}

# Validate all members before extraction, including entry types and paths.
if ! "$ROOT/scripts/check-release.sh" --archive "$ARCHIVE"; then exit 1; fi

mkdir "$TMP/extract" "$TMP/work" "$TMP/bin"
if ! tar -xzf "$ARCHIVE" -C "$TMP/extract"; then
    echo "FAIL: cannot extract $ARCHIVE"
    exit 1
fi
# Move the installation, with spaces in the path, before using it.
DIR=$TMP/moved\ install
mv "$TMP/extract/$name" "$DIR"
# Make the bundle read-only while preserving its read and search permissions.
chmod -R a-w "$DIR/virgil" || exit 1
ln -s "$DIR/virgil-lsp" "$TMP/bin/virgil-lsp"

executables() {
    [ -f "$DIR/virgil-lsp" ] && [ -x "$DIR/virgil-lsp" ] &&
        [ -f "$DIR/virgil-lsp-worker" ] && [ -x "$DIR/virgil-lsp-worker" ]
}
check "virgil-lsp and virgil-lsp-worker are executable" executables

version=$(manifest version)
target=$(manifest target)
virgil_revision=$(manifest virgilRevision)
dirty=$(manifest dirty)

label=$target
if [ "$target" = jvm ]; then label=jvm-$(manifest platform); fi
named() {
    [ "$name" = "virgil-lsp-$version-$label" ] ||
        { echo "archive $name, manifest version $version and target $label"; return 1; }
}
check "archive name matches the manifest" named

files=(virgil-lsp virgil-lsp-worker)
if [ "$target" = jvm ]; then files+=(virgil-lsp.jar virgil-lsp-worker.jar); fi
checksums() {
    local f want got
    for f in "${files[@]}"; do
        want=$(manifest sha256 "$f")
        got=$(sha256 "$DIR/$f")
        [ "$want" = "$got" ] || { echo "$f: manifest $want, file $got"; return 1; }
    done
}
check "executables match the manifest's checksums" checksums

# The bundled runtime, run directly, reports the pinned release.
bundled_java() {
    local out want
    want=Temurin-$(manifest runtime version)
    out=$(run "$DIR/runtime/bin/java" -version 2>&1) || { echo "$out"; return 1; }
    echo "$out"
    echo "$out" | grep -qF "$want" || { echo "no $want in the output"; return 1; }
}
if [ "$target" = jvm ]; then
    check "the bundled Java runtime runs and is $(manifest runtime distribution) $(manifest runtime version)" bundled_java
fi

version_output() {
    local out
    out=$(run "$DIR/virgil-lsp" --version) || { echo "$out"; return 1; }
    echo "$out"
    [ "$(echo "$out" | sed -n 1p)" = "virgil-lsp $version" ] &&
        echo "$out" | grep -qx "  virgil revision: $virgil_revision" &&
        { [ "$dirty" = true ] || ! echo "$out" | grep -q '^  source revision: .*-dirty$'; }
}
check "--version reports the manifest's version and Virgil revision" version_output

cat > "$TMP/work/main.v3" <<'V3'
component Main {
	def main() -> int {
		return Shapes.square(3).area();
	}
}
V3
cat > "$TMP/work/shapes.v3" <<'V3'
class Rect(width: int, height: int) {
	def area() -> int { return width * height; }
}
component Shapes {
	def square(side: int) -> Rect { return Rect.new(side, side); }
}
V3
cat > "$TMP/work/error.v3" <<'V3'
component Main {
	def main() -> int { return Missing.value; }
}
V3

# analyze <server> <expected-exit> <stdout-pattern> <files...>
analyze() {
    local exe=$1 code=$2 pattern=$3 got
    shift 3
    run "$exe" analyze "$@" > "$TMP/analyze" 2>&1
    got=$?
    cat "$TMP/analyze"
    [ "$got" -eq "$code" ] || { echo "exit: expected $code, got $got"; return 1; }
    grep -Eq -- "$pattern" "$TMP/analyze" || { echo "no match for /$pattern/"; return 1; }
}
check "analyze verifies a two-file program" \
    analyze "$DIR/virgil-lsp" 0 '^ok: 2 files parsed and verified$' main.v3 shapes.v3
check "analyze reports a semantic error" \
    analyze "$DIR/virgil-lsp" 1 '^error\.v3:2:[0-9]+: UnresolvedIdentifier' error.v3
check "analyze works through a symlink on PATH" \
    analyze virgil-lsp 0 '^ok: 2 files parsed and verified$' main.v3 shapes.v3

check "no-root lib/util diagnostics, hover, and definition through a symlink in a moved, read-only install" \
    python3 "$ROOT/test/release/bundled-library.py" "$TMP/bin/virgil-lsp"
check "no-root x86-64-linux project: no diagnostics, Pointer hover, and definition into the bundled rt/" \
    python3 "$ROOT/test/release/bundled-library.py" --target "$TMP/bin/virgil-lsp"

echo "$name: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
