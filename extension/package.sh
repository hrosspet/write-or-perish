#!/usr/bin/env bash
# Build the zip for the Chrome Web Store from the COMMITTED files of
# extension/ only (HEAD, not the working tree), then print its file list
# and size.
#
#   extension/package.sh [output-dir]      (default: extension/dist)
#
# The zip holds what the extension runs: manifest.json at its root, the
# scripts, pages, icons and vendor/ libraries. Tests, the store listing
# texts, the README and this script stay out.
set -euo pipefail

repo="$(git rev-parse --show-toplevel)"
cd "$repo"
out="${1:-$repo/extension/dist}"

if ! git diff --quiet HEAD -- extension || [ -n "$(git ls-files --others --exclude-standard -- extension)" ]; then
  echo "warning: extension/ has uncommitted changes; they are NOT in the zip (HEAD is packaged)." >&2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git archive HEAD:extension | tar -x -C "$work"
rm -rf "$work/test" "$work/store" "$work/dist" "$work/README.md" "$work/package.sh"

version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$work/manifest.json")"
mkdir -p "$out"
zip_path="$out/loore-clipper-$version.zip"
rm -f "$zip_path"

# Fixed modification times and sorted names: the same commit gives the
# same zip.
find "$work" -exec touch -t 202001010000 {} +
(cd "$work" && find . -type f | sed 's|^\./||' | LC_ALL=C sort | zip -X -q "$zip_path" -@)

echo "Packaged commit $(git rev-parse --short HEAD), version $version"
unzip -l "$zip_path"
echo "Size: $(wc -c < "$zip_path" | tr -d ' ') bytes -> $zip_path"
