#!/bin/sh
# The ref belongs to the action. GITHUB_SHA belongs to the caller's repository.
set -eu
image=${COVERAGE_IMAGE:-}
pull=missing
if [ -z "$image" ]; then
    : "${COVERAGE_ACTION_REF:?Set the image input when using a local action}"
    image="ghcr.io/aleksandr-kotlyar/coverage-history:$COVERAGE_ACTION_REF"
    # A self-hosted runner may still have the previous master image.
    if [ "$COVERAGE_ACTION_REF" = master ]; then pull=always; fi
fi

# Keep absolute LCOV paths valid and leave generated files owned by the runner.
set -- docker run --rm --pull "$pull" --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$PWD:$PWD" -w "$PWD" \
    -e GITHUB_REPOSITORY -e GITHUB_SERVER_URL -e GITHUB_HEAD_REF -e GITHUB_REF_NAME -e GITHUB_RUN_ID \
    -e CI_DEFAULT_BRANCH -e CI_COMMIT_SHA -e COVERAGE_BRANCH -e COVERAGE_LAYOUT \
    -e COVERAGE_REPORT_FILE -e COVERAGE_HTML_DIR -e COVERAGE_APP -e COVERAGE_NAME \
    -e COVERAGE_TARGETS -e COVERAGE_DIFF_SCRIPT
if [ "$COVERAGE_LAYOUT" = pages ]; then
    # Share only the site and its output file with the native Pages steps.
    scratch=$(mktemp -d "$RUNNER_TEMP/coverage-action.XXXXXX")
    "$@" -v "$scratch:$scratch" -e RUNNER_TEMP="$scratch" -e GITHUB_OUTPUT="$scratch/output" \
        -- "$image" sh /opt/coverage-history/scripts/github.sh
    cat "$scratch/output" >> "$GITHUB_OUTPUT"
else
    # Keep credentials out of Docker arguments, inspect and host files.
    printf '%s' "${S3CFG_CONTENT:-}" | "$@" -i -e RUNNER_TEMP=/tmp \
        -e COVERAGE_PROJECT -e COVERAGE_SERVICE -e COVERAGE_BUCKET \
        -e COVERAGE_S3_PREFIX -e COVERAGE_S3_REGION -e S3_ADDRESSING_STYLE \
        -- "$image" sh /opt/coverage-history/scripts/github.sh
fi
