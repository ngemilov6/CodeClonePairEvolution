#!/usr/bin/env bash
# Run the tests of the pattern detection. Prints PASS or FAIL per test.
set -eo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -r . "$work/patterns"  # Rascal wants the folder to have the project's name
cp test/*.rsc "$work/patterns/src"
jar=$(realpath ../rascal-shell-stable.jar); cd "$work/patterns"
for t in $(cd test && ls *Test.rsc | sed "s/\.rsc$//"); do
    java -jar "$jar" "$t" 2>&1 | grep -v -e '^\[INFO\]' -e '^WARNING' -e '^Job:' -e '^  - |'
done | tee "$work/out"
if grep -q -i -e FAIL -e error "$work/out"; then exit 1; fi
