#!/bin/sh
# The composite actions run in the caller's workspace, beside its coverage artifacts.
set -eu

COVERAGE_INDEXER_DIR=$(cd "$(dirname "$0")/.." && pwd)
export COVERAGE_INDEXER_DIR
export CI_COMMIT_REF_NAME="${GITHUB_HEAD_REF:-$GITHUB_REF_NAME}"
export CI_PROJECT_URL="$GITHUB_SERVER_URL/$GITHUB_REPOSITORY"
export CI_PIPELINE_ID="$GITHUB_RUN_ID"
export CI_PIPELINE_URL="$CI_PROJECT_URL/actions/runs/$CI_PIPELINE_ID"
export CI_COMMIT_URL="$CI_PROJECT_URL/commit/$CI_COMMIT_SHA"

case "$COVERAGE_LAYOUT" in
  pages)
    # Never upload unrelated files from a public/ directory in the checkout.
    export COVERAGE_REQUIRE_REPORT=true
    COVERAGE_PUBLIC_DIR=$(mktemp -d "$RUNNER_TEMP/coverage-pages.XXXXXX")
    export COVERAGE_PUBLIC_DIR
    python3 "$COVERAGE_INDEXER_DIR/indexer.py"
    printf 'site=%s\n' "$COVERAGE_PUBLIC_DIR" >> "$GITHUB_OUTPUT"
    ;;
  s3)
    : "${COVERAGE_BUCKET:?bucket is required for s3}"
    : "${S3CFG_CONTENT:?s3cfg is required}"
    COVERAGE_S3CFG=$(mktemp "$RUNNER_TEMP/coverage-s3cfg.XXXXXX")
    trap 'rm -f "$COVERAGE_S3CFG"' EXIT
    printf '%s\n' "$S3CFG_CONTENT" > "$COVERAGE_S3CFG"
    unset S3CFG_CONTENT
    export COVERAGE_S3CFG
    sh "$COVERAGE_INDEXER_DIR/scripts/publish_s3.sh"
    ;;
  *) echo "destination must be pages or s3" >&2; exit 1 ;;
esac
