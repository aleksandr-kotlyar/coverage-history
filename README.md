# Coverage History

**Track code coverage over time. Host it yourself.**

See how coverage changed since the last run, compare a feature branch with the default branch, and open the original HTML report for any recorded run.

Coverage History turns reports from your existing CI jobs into a single static dashboard. No database or backend required.

## Hosting and integrations

| Hosting | Integration | Status |
| --- | --- | --- |
| GitLab Pages | GitLab CI/CD | Available — publish the generated `public/` directory from your Pages job |
| S3 | GitLab CI/CD Component | In development |
| S3 | GitHub Action | In development |
| GitHub Pages | GitHub Actions | Planned |

## What's in the dashboard?

- Home page: links to all configured coverage targets.
- Target summary page (`/{app}/index.html`):
  - latest run per branch,
  - run date,
  - coverage, previous coverage, diff,
  - comparison against latest default branch coverage.
- Branch history page (`/{app}/branches/{branch-slug}/index.html`):
  - all runs for that branch,
  - run date, commit, pipeline, report link, coverage, `Prev/Diff`.

## How it works

```mermaid
flowchart TD
    Inputs["inputs.py · CI metadata and report paths"] --> Index["indexer.py · Select COVERAGE_LAYOUT"]
    Index -->|pages| PagesLayout["pages.py · Update the Pages cache"]
    Index -->|s3| S3Layout["s3.py · Merge run metadata"]
    Cache["Cached reports and manifests"] --> PagesLayout
    Runs["Run metadata downloaded from S3"] --> S3Layout
    PagesLayout --> History["history.py · Group runs and calculate coverage changes"]
    S3Layout --> History
    History --> Render["render.py · Build standalone HTML pages"]
    Assets["assets/ · CSS and JavaScript"] --> Render
    Render -->|pages| Public["public/"] --> Pages["GitLab Pages"]
    Render -->|s3| Plan["Local files and upload plan"] --> Publish["publish_s3.sh"] --> Bucket["S3 bucket"]
```

Both layouts use [history.py](history.py) to order runs by numeric pipeline ID.
`Prev` and `Diff` compare consecutive runs on the same branch. The dashboard also compares
each branch's latest coverage with the latest run on the default branch.

[render.py](render.py) embeds the styles and table sorting script in the generated HTML.
Each dashboard page works on its own, without a separate asset upload or a frontend build.

## Input Contract

`COVERAGE_TARGETS` must be provided from outside as a JSON array:

```json
[
  { "app": "app-a", "name": "APP A", "job_name": "unit_tests_a" },
  { "app": "app-b", "name": "APP B", "job_name": "unit_tests_b" }
]
```

Required fields per target:

- `app`
- `name`
- `job_name`

Optional fields per target:

- `html_dir`: directory with the HTML report, default `build/coverage_html_<job_name>`
- `summary_file`: file with the `lines XX%` line, default `build/coverage-summary_<job_name>.txt`

Validation behavior:

- If a target is missing required fields, it is skipped.
- If at least one valid target exists, job continues and prints a colored warning at the end.
- If no valid targets exist, job fails (`exit 1`).

## Expected CI Environment

Used variables:

- `CI_PROJECT_URL`
- `CI_COMMIT_REF_NAME`
- `CI_COMMIT_SHA`
- `CI_COMMIT_SHORT_SHA`
- `CI_PIPELINE_ID`
- `CI_PIPELINE_CREATED_AT` (optional, fallback: current UTC time)
- `CI_DEFAULT_BRANCH` (optional, fallback: `master`)
- `COVERAGE_TARGETS` (required JSON)
- `COVERAGE_BRANCH` (optional): the branch name to store the run under. Set it to
  `CI_MERGE_REQUEST_SOURCE_BRANCH_NAME` in merge request pipelines, where `CI_COMMIT_REF_NAME`
  is `refs/merge-requests/<iid>/head`.

Expected artifact layout per target:

- HTML report: `build/coverage_html_<job_name>/index.html`
- Summary file: `build/coverage-summary_<job_name>.txt` (for `lines XX%`)

## S3 Layout

`COVERAGE_LAYOUT=s3` publishes one target per job into an object storage bucket instead of
GitLab Pages. The indexer itself only reads and writes local directories; storage access
belongs to `scripts/publish_s3.sh` and the CI template.

Tree under `COVERAGE_S3_PREFIX`/`COVERAGE_PROJECT`/`COVERAGE_SERVICE` (defaults
`coverage`/`CI_PROJECT_NAME`):

```text
index.html                                        service index: latest run per branch
branches/<branch-key>/index.html                  history of the branch
branches/<branch-key>/latest/index.html           redirect to the newest report of the branch
branches/<branch-key>/runs/<run-key>/index.html   run summary
branches/<branch-key>/runs/<run-key>/coverage-summary.json
branches/<branch-key>/runs/<run-key>/html/        the HTML report of the producer job
manifests/index.json                              service manifest
manifests/branches/<branch-key>.json              branch manifest
manifests/runs/<run-key>.json                     run metadata, written once per run
```

- `branch-key` is `slugify(raw branch name)` plus 8 hex characters of `sha1` of the raw name,
  so slashes never reach storage and `feature/foo`, `feature-foo` and `feature_foo` differ.
- `run-key` is `<CI_PIPELINE_ID>-<CI_COMMIT_SHORT_SHA>`: the same commit in two pipelines
  is stored twice, a retried job of one pipeline rewrites its own run.
- History comes only from the run metadata downloaded before the job
  (`$COVERAGE_STATE_DIR/manifests/runs/*.json`). The pages and the other manifests are
  derived from it and rewritten on every publish, so a lifecycle rule that deletes old
  objects keeps the tree consistent.
- `latest/` is last writer wins. A run does not update it when the downloaded metadata
  already contains a newer pipeline of the same branch.
- Pages and manifests carry relative paths only. Pipeline and commit are identified by their
  ids, without links: no URL of the code host or of the storage is published.

Variables of the s3 layout:

- `COVERAGE_PROJECT` (default `CI_PROJECT_NAME`), `COVERAGE_SERVICE` (required): path segments
- `COVERAGE_S3_PREFIX` (default `coverage`)
- `COVERAGE_STATE_DIR` (default `.coverage-state`): directory with the downloaded run metadata;
  the upload plan is written to `publish.paths` inside it, one `<local path> <storage key>` per line
- `COVERAGE_PUBLIC_DIR` (default `public`)

A missing HTML report, a summary without `lines XX%` or more than one target fail the job.

### Publishing with the CI template

`templates/s3-publish.gitlab-ci.yml` defines the hidden job `.coverage_publish_s3`.
It uses `CI_JOB_TOKEN` to download the indexer, shared modules, `s3.py`, the files in `assets/`
and `scripts/publish_s3.sh` from the same GitLab ref. The script reads AWS credentials from
the `COVERAGE_S3CFG` file variable, downloads earlier run metadata, runs the indexer
and uploads the files listed in the plan with `s5cmd cp`. It never deletes objects.

The repository holds no name of a bucket, storage or image: the job takes them from CI/CD
variables, and the job log never shows them. The output of `s5cmd` and the message of `curl`
are neither shown nor stored: the log names the operation and the exit code only. The job
image needs `sh`, `python3`, `s5cmd` and `curl`; the job names it.

```yaml
include:
  - project: your-group/coverage-history
    file: templates/s3-publish.gitlab-ci.yml
    ref: v1.2.3

unit_coverage_publish:
  extends: .coverage_publish_s3
  stage: report
  image: an image with sh, python3, s5cmd and curl
  needs: [{ job: unit_coverage, artifacts: true }]
  variables:
    COVERAGE_SERVICE: unit
    COVERAGE_S3CFG: "$S3CMD_REPORTS"
    COVERAGE_INDEXER_PROJECT: your-group%2Fcoverage-history
    COVERAGE_INDEXER_REF: v1.2.3
    COVERAGE_TARGETS: '[{"app":"unit","name":"Unit","job_name":"unit_coverage","html_dir":"reports/coverage/html","summary_file":"reports/coverage/summary.txt"}]'
```

Variables of the project (CI/CD settings) and of the job:

- `COVERAGE_BUCKET`: the bucket, a masked variable of the project. Its value is not stored in
  the repository.
- `COVERAGE_S3CFG`: a File variable with an s3cfg allowed to write to the bucket. Keys:
  `access_key`, `secret_key`, `host_base`, optional `use_https` and `bucket_location`.
- `COVERAGE_S3_REGION` (optional): the region that signs the requests. Without it the script
  takes `bucket_location` of the s3cfg, without both `s5cmd` asks the storage.
- `COVERAGE_INDEXER_PROJECT`, `COVERAGE_INDEXER_REF`: the job downloads the indexer sources
  from there. `COVERAGE_INDEXER_REF` must equal the `ref` of the include. GitLab does not
  create any pipeline of the consuming project while the included ref does not exist:
  publish the tag of the indexer project first, add the include after that.
- `COVERAGE_PROJECT` is optional, the default is `CI_PROJECT_NAME`.
- `resource_group` serializes the publishers of one service, so pipelines of the service
  upload one after another.
- Reading the indexer sources with the job token works for public and internal projects
  unless the instance limits the job token scope; then add the consuming project to the job
  token allowlist of the indexer project.
- `s5cmd` reports an empty prefix and a failed listing with the same exit code. The script
  treats only the `no object found` message as the first run and stops on anything else.
- `s5cmd` addresses the bucket in the request path by default and lists with `ListObjectsV2`;
  for a storage without `ListObjectsV2` add `--use-list-objects-v1`.
- Do not enable the CI debug trace for the job: it prints every variable.

## Local Run

If you copy the generator into another project, keep `inputs.py`, `history.py`, `render.py` and
[assets/](assets/) next to [indexer.py](indexer.py). Include [pages.py](pages.py) for Pages,
[s3.py](s3.py) for S3, or both for a generator that supports either layout.
Run it from the directory containing your CI artifacts.

```bash
export COVERAGE_TARGETS='[
  {"app":"app-a","name":"APP A","job_name":"unit_tests_a"},
  {"app":"app-b","name":"APP B","job_name":"unit_tests_b"}
]'
python3 indexer.py
```

Output folders:

- `public/` (static pages to publish)
- `.pages-cache/` (manifests + copied reports)

## Tests

```bash
python3 -m unittest discover -s tests
python3 tests/check_publish_with_s5cmd.py
```

The unit tests work on synthetic reports in a temporary directory with a stub of `s5cmd`,
without network or storage. The second command needs the real `s5cmd` on `PATH` and runs
the publish script against an in-process fake S3 on the loopback interface: the first run
of a service, the download of earlier runs, the signature made with a secret key that
contains `=`, a refused listing and an unreachable endpoint (that one waits for the retries
of `s5cmd`, about a minute).

The values of the tests are synthetic and share one token. Successful and failed jobs are
checked for the token: it never shows up in a job log, in an upload plan or in a published
file, and the shell block of the template prints neither the URL of its request nor the
message of `curl`. The test double of `s5cmd` names the keys and a foreign address in every
error it reports: the job log gets the operation and the exit code only, the state directory
keeps the downloaded metadata and the upload plan and nothing else.

## Keeping history across runs

For GitLab Pages, save and restore both `.pages-cache/manifests/` and `.pages-cache/reports/` between runs.
The indexer removes entries from the manifest when it cannot find the corresponding report's `index.html`.

If concurrent pipelines share a cache, one pipeline can overwrite another's updates.
Serialize updates to the shared history to avoid losing runs.

For S3, the publisher rebuilds history from the [run metadata in the bucket](#s3-layout).

## Docker

Build:

```bash
docker build -t coverage-history .
```

Run:

```bash
docker run --rm \
  -e COVERAGE_TARGETS='[{"app":"app-a","name":"APP A","job_name":"unit_tests_a"}]' \
  -v "$PWD:/work" \
  coverage-history
```

## Repository Notes

- [Dashboard generator](indexer.py)
- [Dockerfile](Dockerfile)
- [GitLab CI job for building and pushing the Docker image](.gitlab-ci-cov.yaml)
- [S3 publishing template](templates/s3-publish.gitlab-ci.yml)
- [S3 publishing script](scripts/publish_s3.sh)
- [Unit tests](tests/test_indexer.py) and [local S3 integration tests](tests/check_publish_with_s5cmd.py)

## Consulting

If your team wants to adapt this project for enterprise-grade shared storage and concurrency guarantees, I can support design and implementation as a dedicated consulting engagement.
