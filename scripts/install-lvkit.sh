#!/bin/sh
# Installs lvkit $LVKIT_VERSION with the fixes it doesn't have yet (scripts/lvkit-patches; each says what and
# where it's reported), for every job of VI Review Publish that runs lvkit. One that no longer applies, to a new
# lvkit or one with the fix, fails here: remove or update it.
set -e
root="$(cd "$(dirname "$0")/.." && pwd)"
python -m pip install "lvkit==$LVKIT_VERSION"
site="$(python -c 'import lvkit, pathlib; print(pathlib.Path(lvkit.__file__).parent.parent)')"
for fix in "$root"/scripts/lvkit-patches/*.patch; do
  [ -e "$fix" ] || continue
  patch -p2 --forward --batch -d "$site" -i "$fix"
done
