# Coverage History reference

[Quick start](../README.md) · [Local demo](#try-it-locally) ·
[Storage](#storage-and-retention) · [Tests](#docker-and-tests)

## Report inputs

Use the first column in GitHub Actions and GitLab components.
Use the second for the Python CLI or the standalone GitLab template.

| Input | Environment variable | Purpose |
| --- | --- | --- |
| `report-file` | `COVERAGE_REPORT_FILE` | Line coverage and deltas |
| `html-dir` | `COVERAGE_HTML_DIR` | Your HTML directory with `index.html` |
| `app` | `COVERAGE_APP` | Pages path, defaults to the repository name |
| `name` | `COVERAGE_NAME` | Dashboard title, defaults to `app` |
| `targets` | `COVERAGE_TARGETS` | JSON array of reports |
| `diff-script` | `COVERAGE_DIFF_SCRIPT` | Custom comparison executable |

See [supported reports](../README.md#choose-a-report). GitHub Actions
and GitLab components supply the CI metadata. On pull requests GitHub
uses the source branch and head SHA. For a trusted pull request, check out
the measured commit if you want to show source lines. On merge requests
GitLab uses the source branch name and the pipeline commit.

For Pages, use a distinct `cache-key` for each dashboard. Keep it stable
across runs and upgrades. The cache includes dashboards, reports and
private comparison inputs.

## Light and dark themes

The dashboard follows your system theme until you select **Light** or
**Dark**. Your browser remembers the choice for this site.

Coverage History detects the HTML generator independently of `report-file`.
It switches gcovr's GitHub themes and uses the built-in dark styles in
coverage.py, LLVM and ReportGenerator when available. It supplies dark
palettes for LCOV `genhtml` reports and diffs, JaCoCo and Istanbul.
Unrecognized HTML keeps its original styles.

Pages applies themes to cached runs too. S3 applies them to new uploads.

## Multiple apps

For multiple apps on Pages, pass this JSON array as the string `targets`
(`COVERAGE_TARGETS`). Omit the single-report inputs. Use underscores
inside the JSON and give each app a unique directory.

```json
[
  {
    "app": "backend",
    "report_file": "backend/coverage.xml",
    "html_dir": "backend/htmlcov"
  },
  { "app": "frontend", "report_file": "frontend/lcov.info" }
]
```

S3 accepts one report per job. Use a separate `service` for each history.
The Action and S3 component default to `unit`.

## Comparisons

**Diff** links to the comparison with the previous pipeline on the branch.
**Vs master** compares against the latest published pipeline on the default
branch. The column uses your default branch name.
Without matching HTML the delta stays visible as text.

Both CI images include Git and LCOV 2.6. For local CLI runs, put Git and
`genhtml` on `PATH`. Check out the measured commit with its history. Use
tracked source paths relative to the repository root in the LCOV file.

Coverage History runs `git diff` and `genhtml` for each available baseline.
The first run stores a baseline. Missing commits, tools or baselines leave the
corresponding delta as text. Without HTML the percentage stays visible as text too.

In GitHub Actions use `actions/checkout` with `fetch-depth: 0` before publishing.
Both GitLab components fetch full history. For a standalone GitLab template job
set `GIT_STRATEGY: fetch` and `GIT_DEPTH: "0"`.

To use another tool, set `diff-script` (`COVERAGE_DIFF_SCRIPT` in CLI jobs) to
a trusted executable. It receives `COVERAGE_CURRENT_FILE` and `COVERAGE_BASE_FILE`
and writes `index.html` and its assets under `COVERAGE_DIFF_DIR`.
The script also gets `COVERAGE_PROJECT`, `COVERAGE_SERVICE`, `COVERAGE_APP`,
`COVERAGE_BRANCH`, `COVERAGE_DEFAULT_BRANCH`, `COVERAGE_BASE_BRANCH`,
`COVERAGE_PIPELINE_ID` and `COVERAGE_BASE_PIPELINE_ID`.

Automatic LCOV comparisons and custom scripts save raw inputs in the Pages
cache or under `<prefix>/<project>/<service>/inputs/<run-key>` in S3.
Restrict access to reports that contain private source code.

For prebuilt comparisons, set `"diff_dir": "build/comparisons"` in a target.
Put the comparison against pipeline 105 in `build/comparisons/105/index.html`.
Prebuilt comparisons take precedence over a script or automatic diff.

## Standalone GitLab template

Use the [template](../ci/s3-publish.gitlab-ci.yml) if you need to extend
a GitLab job directly. Set up the [S3 credentials](../README.md#s3).
Set the project CI/CD variable `COVERAGE_HISTORY_SHA` to the full SHA of a
released commit with a published image so the template and image stay in sync.

```yaml
include:
  - project: aleksandr-kotlyar/coverage-history
    file: /ci/s3-publish.gitlab-ci.yml
    ref: $COVERAGE_HISTORY_SHA

coverage_s3:
  extends: .coverage_publish_s3
  stage: deploy
  image: registry.gitlab.com/aleksandr-kotlyar/coverage-history:$COVERAGE_HISTORY_SHA
  needs: [{ job: unit, artifacts: true }]
  variables:
    GIT_STRATEGY: fetch
    GIT_DEPTH: "0"
    COVERAGE_SERVICE: unit
    COVERAGE_REPORT_FILE: build/coverage.info
  rules:
    - if: '$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
```

The template serializes uploads per service within a project and defaults to
`allow_failure: true`. Override it if a failed publication should fail the pipeline.
This job runs on the default branch. For trusted merge requests, the publisher picks
up the source branch name automatically once you enable the job in `rules`.
Keep credentials restricted to trusted jobs and leave CI debug tracing off.

Serve `coverage/<CI_PROJECT_PATH>/unit/index.html` through your storage's HTTP endpoint
or a static web server. The publisher leaves bucket access settings unchanged.

## Virtual-hosted addressing

Some S3 providers require `bucket.storage.example.com/key` and reject
`storage.example.com/bucket/key` with `VirtualHostDomainRequired`.
Keep `host_base = storage.example.com` in the S3 config. The client adds
the bucket name from the job.

Both CI images include the [terryrankine v2.4.2 fork](https://github.com/terryrankine/s5cmd/releases/tag/v2.4.2)
of `s5cmd`. For a custom image, check that `s5cmd --help` lists
`S3_ADDRESSING_STYLE`.

Set `S3_ADDRESSING_STYLE: virtual` in the GitHub Action step's `env` or
in the GitLab publishing job's `variables`. The GitLab example below
uses the default service name `unit`.

```yaml
publish-s3-unit:
  variables:
    S3_ADDRESSING_STYLE: virtual
```

## Concurrent publishers

All branches of a service update the same S3 dashboard. If two jobs read
the same index, the last upload can hide the other job's update. Queue
the entire publishing job, from the first history read to the last upload.
Builds and tests can still run in parallel.

- **GitHub Actions** — use the same [job concurrency group](../README.md#s3-and-minio)
  across workflows and branches in the repository. Keep `queue: max` and
  leave `cancel-in-progress` off. GitHub cancels new arrivals when 100 jobs
  are already waiting.
- **GitLab** — the S3 component and standalone template set
  [`resource_group`](https://docs.gitlab.com/ci/yaml/#resource_group) to
  `coverage-publish-$COVERAGE_SERVICE`. Once publication starts,
  `interruptible: false` protects it from auto-cancellation by newer commits.
  Pending jobs can still be canceled.

There is [no S3 lock](https://github.com/aleksandr-kotlyar/coverage-history/issues/25).
CI groups cannot coordinate separate repositories, CI providers or manual CLI runs.
Route all writes to a given bucket and service path through one queue, or
give each writer a separate path. If GitHub and GitLab both publish
`team/api` to the same bucket, use a different `prefix` for each provider.

## Storage and retention

Pages and S3 embed history in the same HTML dashboards. Paths below are
relative to `<app>/` on Pages and `<prefix>/<project>/<service>/` on S3.

```text
index.html                                      latest result per branch
branches/<branch-key>/index.html                branch history
branches/<branch-key>/latest/index.html         redirect to the latest report
branches/<branch-key>/<run-key>/html/           full HTML report
branches/<branch-key>/<run-key>/diff/<base-pipeline-id>/
```

A branch key combines a slug with eight hex digits of the SHA-1 of the
branch name. This distinguishes `feature/foo` from `feature-foo`. A run key
combines the pipeline ID and short commit SHA with a hyphen. A retry
replaces that run. Late runs leave the newest report at `latest/`. If the
newest run has only a percentage, `latest/` redirects to the branch history.

### Pages cache

Each deployment rebuilds the site from the HTML indexes under
`.pages-cache/indexes/<app>/` and the files under `.pages-cache/reports/<app>/`.
Raw comparison inputs stay under `.pages-cache/inputs/<app>/` outside the site.
The first upgrade imports `manifests/<app>.json` from the cache and retires it
after writing the indexes. Existing report links still work. Update bookmarks
to branch histories using the dashboard links.

If a cached index is unreadable or a known branch index is missing, publication
stops. Restore the last good cache before retrying. A missing app index can be
rebuilt from the branch indexes. An expired cache starts a new history.

### S3

The default prefix is `coverage`. GitHub uses `<owner>/<repository>` unless
you set `project`. GitLab uses `CI_PROJECT_PATH`, including subgroups, so
`team-a/api` and `team-b/api` have separate histories.

Changing the project path starts a new history. Existing objects stay in
place. To keep the previous GitLab path, set the following in `.gitlab-ci.yml`
before upgrading. Only use this when the old path is unique in the bucket.

```yaml
variables:
  COVERAGE_PROJECT: "$CI_PROJECT_NAME"
```

The service and branch dashboards embed their history as JSON in
`<script type="application/json" id="coverage-data">`. A normal publish reads
just these two pages, plus up to two raw inputs from `inputs/<run-key>`
for detailed comparisons. Only HTML reports and diffs create objects under
the run key.

Readers can see the pipeline links built from `CI_PIPELINE_URL` and the
embedded metadata, including full commit IDs. Keep raw inputs private.

Upgrade all publishers for a service together.
The first upgrade reads the old `manifests/runs/*.json` and rebuilds the
branch pages. Old reports stay at their original `runs/<run-key>/` URLs.
New jobs neither write manifests nor delete objects. If the service page
is missing, the publisher looks for branch pages to rebuild it. A missing
history for a known branch or unreadable data stops publication.

Manage retention outside Coverage History. Keep both levels of index pages
for the life of the service. Expiring a report does not remove its link
from embedded history. After an interrupted upload, rerun the publishing
job to finish updating the pages and redirect.

HTTPS is the default. The s3cfg file supports `use_https` and
`bucket_location`. Set `COVERAGE_S3_REGION` to override the signing region.

For local S3 builds, put the previous dashboards at the same relative
paths under `COVERAGE_STATE_DIR`. The indexer writes `publish.paths` there
and builds files in `COVERAGE_PUBLIC_DIR`. The defaults are
`.coverage-state` and `public`.

## How it works

```mermaid
flowchart TD
    Inputs["CI metadata and reports"] --> Index["indexer.py"]
    Index -->|pages| PagesLayout["pages.py"]
    Index -->|s3| S3Layout["s3.py"]
    Cache["Cached HTML indexes and reports"] --> PagesLayout
    Runs["Service and branch indexes from S3"] --> S3Layout
    PagesLayout --> History["history.py"]
    S3Layout --> History
    History --> Render["render.py"]
    Assets["CSS and JavaScript"] --> Render
    Render -->|pages| Pages["GitHub Pages or GitLab Pages"]
    Render -->|s3| Plan["Local files and upload plan"]
    Plan --> Publish["publish_s3.sh"] --> Bucket["S3 bucket"]
```

[inputs.py](../inputs.py) reads CI metadata and report paths. The indexer
selects [pages.py](../pages.py) or [s3.py](../s3.py) from `COVERAGE_LAYOUT`.
Both use [line_coverage.py](../line_coverage.py) for totals,
[history.py](../history.py) for keys, history and deltas, [diff_reports.py](../diff_reports.py)
for reports and comparisons, and [render.py](../render.py) for the dashboard.

For custom CI jobs, pass `CI_COMMIT_REF_NAME`, `CI_COMMIT_SHA`,
`CI_PIPELINE_ID` and `CI_PROJECT_URL` for Pages links. `COVERAGE_BRANCH`
overrides the ref name. The short SHA defaults to the first eight characters
of the SHA, `CI_PIPELINE_CREATED_AT` to the current UTC time and
`CI_DEFAULT_BRANCH` to `master`. S3 requires a numeric pipeline ID and a
short or full commit SHA.

## Try it locally

From the repository root, run this Bash example with Python 3. It builds
the S3 dashboard in a temporary directory without credentials or a bucket.

```bash
(
  set -eu
  indexer="$PWD/indexer.py"
  cd "$(mktemp -d)"
  export COVERAGE_LAYOUT=s3 COVERAGE_PROJECT=shop COVERAGE_SERVICE=unit
  export COVERAGE_PUBLIC_DIR=public COVERAGE_STATE_DIR=.coverage-state COVERAGE_S3_PREFIX=coverage
  export COVERAGE_NAME=Checkout COVERAGE_REPORT_FILE=build/coverage.xml COVERAGE_HTML_DIR=build/coverage_html_unit
  export CI_DEFAULT_BRANCH=main
  mkdir -p build/coverage_html_unit .coverage-state/branches

  run() {
    echo "<body><h1>$2 · $3% line coverage</h1></body>" > build/coverage_html_unit/index.html
    echo "<coverage lines-valid='100' lines-covered='$3'/>" > build/coverage.xml
    CI_PIPELINE_ID="$1" COVERAGE_BRANCH="$2" CI_COMMIT_SHORT_SHA="$4" \
      python3 "$indexer"
    # Keep only dashboard pages as state for the next job.
    cp public/index.html .coverage-state/
    for page in public/branches/*/index.html; do
      dest=".coverage-state/${page#public/}"
      mkdir -p "$(dirname "$dest")"
      cp "$page" "$dest"
    done
  }

  run 101 main            78 a4f812c0
  run 102 feature/express 76 d745f915
  run 103 main            80 b8c1f946
  run 104 fix/tax         79 c890f42a
  run 105 feature/express 84 1cd53cde
  echo "$PWD/public/index.html"
)
```

Open the file printed on the last line. Select **feature/express** to see pipelines
**#105** and **#102**. The highest numeric pipeline ID comes first, even if an older
pipeline finishes later. Pipeline IDs appear as text in this local demo.

## Docker and tests

[GitHub Actions](../.github/workflows/test-actions.yml) and [GitLab CI](../.gitlab-ci-cov.yaml)
build the same [Dockerfile](../Dockerfile) for Linux amd64 and arm64.
Both publish full commit SHA tags for `master`, `release/*` branches and
version tags.

| Publisher | Default image |
| --- | --- |
| GitHub Action | `ghcr.io/aleksandr-kotlyar/coverage-history:<action-ref>` |
| GitLab component | `registry.gitlab.com/aleksandr-kotlyar/coverage-history:<component-sha>` |

Each registry keeps intermediate builds until a release. After a stable
GitHub Release is published and its image is available, GHCR removes
SHA-only versions built before the release commit. GitLab removes those
SHA tags after publishing the component. Both keep the current `master`
and every commit tagged `vX.Y.Z`, including older releases. Using the
release commit time protects newer builds even if cleanup runs late.
For long-lived pins, use a release SHA or mirror the image yourself.

On GitHub use a published SHA, version tag or `master`. The composite
Action runs Docker on the runner. Pages caching, artifact upload and
deployment stay on the runner. The workspace is mounted at the same path
inside the container. Store the report, HTML and executable `diff-script`
there. A script that needs additional tools can use a derived image.

Both platforms accept an optional `image` input with a full image reference
for a trusted mirror or derivative. For local Actions (`uses: ./`), set
`image` to the image you built. Custom images should inherit the matching
publisher version and keep its commands and scripts in place.

For local use, build from the repository root and run from the directory
containing the artifacts. The default Pages
layout writes `public/` and `.pages-cache/` in that directory.

```bash
docker build -t coverage-history .
docker run --rm -v "$PWD:/work" \
  -e COVERAGE_APP=shop -e COVERAGE_REPORT_FILE=build/coverage.info \
  -e COVERAGE_HTML_DIR=build/html \
  -e CI_COMMIT_REF_NAME -e CI_COMMIT_SHA -e CI_PIPELINE_ID -e CI_PROJECT_URL \
  -e CI_DEFAULT_BRANCH -e CI_PIPELINE_CREATED_AT coverage-history
```

Run the [test suite](../tests/) with Python 3 and Git. The
[integration tests](../tests/check_publish_with_s5cmd.py) use a real
`s5cmd` on `PATH` and a local test server. Neither suite needs a bucket.
The [virtual-hosted addressing](#virtual-hosted-addressing) test skips
clients that do not advertise `S3_ADDRESSING_STYLE`.

```bash
python3 -m unittest discover -s tests
python3 tests/check_publish_with_s5cmd.py
```
