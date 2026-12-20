#!/bin/sh
set -eu

patch=$(mktemp)
trap 'rm -f "$patch"' EXIT
git diff --no-prefix "$COVERAGE_BASE_SHA" "$COVERAGE_COMMIT_SHA" -- demo/checkout.py demo/rates.py > "$patch"
set -- "$COVERAGE_CURRENT_FILE" --baseline-file "$COVERAGE_BASE_FILE"
if [ -s "$patch" ]; then set -- "$@" --diff-file "$patch"; fi
genhtml "$@" \
    --title "Checkout #$COVERAGE_PIPELINE_ID vs $COVERAGE_BASE_BRANCH #$COVERAGE_BASE_PIPELINE_ID" \
    -o "$COVERAGE_DIFF_DIR"
