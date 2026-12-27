#!/bin/sh
# Check the objects downloaded from the temporary bucket, including the LCOV baseline.
set -eu
run=$1
cd build/published
set -- branches/*
test "$#" -eq 1
branch=$1
report="$run/html/index.html"
grep -Fq "$branch/$report" index.html
grep -Fq "$report" "$branch/index.html"
grep -Fq "../$report" "$branch/latest/index.html"
test -s "$branch/$report"
cmp ../current.info "inputs/$run"
echo "Verified both indexes, latest, HTML and LCOV for $run"
