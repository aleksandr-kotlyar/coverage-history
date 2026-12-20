#!/bin/sh
# Publishes a coverage report to S3 for the .coverage_publish_s3 CI template, the same way
# the Allure jobs do it: with s5cmd. Downloads the metadata of previous runs, runs the
# indexer and uploads the run in the order of its plan. Never deletes stored objects.
#
# The job log gets neither the bucket, nor the storage endpoint, nor the keys, nor any other
# address: they come from variables and from the s3cfg file, and the output of s5cmd is
# never shown and never stored. The log names the operation and the exit code only.
set -eu

fail() {
    echo "ERROR: $*" >&2
    exit 1
}

require_var() {
    eval "value=\${$1:-}"
    [ -n "$value" ] || fail "$1 is not set"
}

require_var COVERAGE_BUCKET
# The project segment of the storage path is the project of the pipeline unless the job names
# another one, the same default as in s3.py.
COVERAGE_PROJECT="${COVERAGE_PROJECT:-${CI_PROJECT_NAME:-}}"
require_var COVERAGE_PROJECT
export COVERAGE_PROJECT
require_var COVERAGE_SERVICE
require_var COVERAGE_S3_PREFIX
require_var COVERAGE_INDEXER_DIR
require_var COVERAGE_S3CFG
[ -f "$COVERAGE_S3CFG" ] || fail "COVERAGE_S3CFG must point to an s3cfg file"
[ -f "$COVERAGE_INDEXER_DIR/indexer.py" ] || fail "indexer.py is not found in $COVERAGE_INDEXER_DIR"
command -v s5cmd >/dev/null 2>&1 || fail "s5cmd is not installed"

PYTHON=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
[ -n "$PYTHON" ] || fail "python3 is required to run the coverage indexer"

# Every job gets its own empty state directory, so files of another job can never leak in.
# Raw comparison inputs stay separate from the public run directory.
state_dir="$(mktemp -d)"
trap 'rm -f "$state_dir/input"' EXIT
export COVERAGE_STATE_DIR="$state_dir"
mkdir -p "$state_dir/manifests/runs"

# In merge request pipelines CI_COMMIT_REF_NAME is refs/merge-requests/<iid>/head.
COVERAGE_BRANCH="${COVERAGE_BRANCH:-${CI_MERGE_REQUEST_SOURCE_BRANCH_NAME:-${CI_COMMIT_REF_NAME:-unknown}}}"
export COVERAGE_BRANCH

# s5cmd takes AWS credentials, the storage is described by an s3cfg (a File variable), so the
# keys of the file are mapped here. The value starts after the first "=" and may contain "=".
# The values are exported, never printed.
s3cfg_value() {
    awk -v key="$1" '
        index($0, "=") > 0 {
            name = substr($0, 1, index($0, "=") - 1)
            value = substr($0, index($0, "=") + 1)
            gsub(/^[ \t]+|[ \t\r]+$/, "", name)
            gsub(/^[ \t]+|[ \t\r]+$/, "", value)
            if (name == key) { print value; exit }
        }' "$COVERAGE_S3CFG"
}

AWS_ACCESS_KEY_ID="$(s3cfg_value access_key)"
AWS_SECRET_ACCESS_KEY="$(s3cfg_value secret_key)"
host_base="$(s3cfg_value host_base)"
[ -n "$AWS_ACCESS_KEY_ID" ] || fail "access_key is missing in the s3cfg file"
[ -n "$AWS_SECRET_ACCESS_KEY" ] || fail "secret_key is missing in the s3cfg file"
[ -n "$host_base" ] || fail "host_base is missing in the s3cfg file"
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY

# The region signs the requests: COVERAGE_S3_REGION when the job sets it, else bucket_location
# of the s3cfg. Without both s5cmd takes the region of the bucket from the storage.
AWS_REGION="${COVERAGE_S3_REGION:-$(s3cfg_value bucket_location)}"
if [ -n "$AWS_REGION" ]; then
    export AWS_REGION
fi

scheme=https
case "$(s3cfg_value use_https)" in
    False|false|no|No|0) scheme=http ;;
esac

# Runs s5cmd without showing or storing its output: it can name the bucket, the endpoint, the
# keys or any other address. The error text stays in the shell variable s5cmd_error until the
# next call, the exit code in s5cmd_status. The job log gets a fixed name of the operation
# and the exit code, nothing more.
run_s5cmd() {
    s5cmd_error=""
    s5cmd_status=0
    s5cmd_error="$(s5cmd --endpoint-url "$scheme://$host_base" "$@" 2>&1 1>/dev/null)" || s5cmd_status=$?
}

report_s5cmd() {
    if [ "$s5cmd_status" -eq 0 ]; then
        echo "$1: ok"
    else
        echo "$1: failed, s5cmd exit code $s5cmd_status" >&2
    fi
}

runs_prefix="$COVERAGE_S3_PREFIX/$COVERAGE_PROJECT/$COVERAGE_SERVICE/manifests/runs"
# s5cmd exits with code 1 both for an empty prefix ("no object found") and for a failed
# listing (an API error). Only the first one is the first run of the service; any other
# message stops the job, otherwise the run would be published without history and could
# roll latest/ back.
run_s5cmd ls "s3://$COVERAGE_BUCKET/$runs_prefix/"
case "$s5cmd_error" in
    *"no object found"*) has_previous_runs=false ;;
    *) has_previous_runs=true ;;
esac
s5cmd_error=""
if [ "$has_previous_runs" = false ]; then
    echo "No previous run metadata, this is the first published run of the service."
else
    report_s5cmd "Listing of the metadata of earlier runs"
    [ "$s5cmd_status" -eq 0 ] || fail "cannot list the metadata of earlier runs, the job stops to keep the published history and latest intact"
    run_s5cmd cp --sp "s3://$COVERAGE_BUCKET/$runs_prefix/*" "$state_dir/manifests/runs/"
    report_s5cmd "Download of the metadata of earlier runs"
    [ "$s5cmd_status" -eq 0 ] || fail "cannot download the metadata of earlier runs, the job stops to keep the published history and latest intact"
fi

COVERAGE_S3_ENDPOINT="$scheme://$host_base" "$PYTHON" "$COVERAGE_INDEXER_DIR/indexer.py"
[ -s "$state_dir/publish.paths" ] || fail "indexer did not write $state_dir/publish.paths"

# The plan lists "<local path> <storage key>" per line: the run itself first, latest/ last.
# A failed upload stops the job, so nothing after it is published.
while IFS=' ' read -r local_path remote_key; do
    [ -n "$local_path" ] || continue
    run_s5cmd cp --sp "$local_path" "s3://$COVERAGE_BUCKET/$remote_key"
    report_s5cmd "Upload $remote_key"
    [ "$s5cmd_status" -eq 0 ] || fail "the upload failed, nothing after this plan line is published"
done < "$state_dir/publish.paths"
echo "Upload finished."
