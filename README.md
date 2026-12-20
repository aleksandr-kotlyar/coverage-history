# Coverage History

[![Latest release](https://img.shields.io/github/v/release/aleksandr-kotlyar/coverage-history?label=Release&color=2ea44f)](https://github.com/aleksandr-kotlyar/coverage-history/releases/latest)
[![GitHub Marketplace](https://img.shields.io/badge/GitHub-Marketplace-24292f?logo=github&logoColor=white)](https://github.com/marketplace/actions/coverage-history-for-s3)
[![GitLab CI/CD Catalog](https://img.shields.io/badge/GitLab-CI%2FCD%20Catalog-fc6d26?logo=gitlab&logoColor=white)](https://gitlab.com/explore/catalog/aleksandr-kotlyar/coverage-history)

Track line coverage across branches and pipelines on GitHub Pages, GitLab Pages,
S3 or MinIO. Open the full report from **Coverage**. With LCOV and
`genhtml`, **Diff** and **Vs master** open line-by-line comparisons.

[GitHub Pages demo](https://aleksandr-kotlyar.github.io/coverage-history/checkout/) ·
[GitLab Pages demo](https://coverage-history-447715.gitlab.io/checkout/) ·
[Example diff](https://aleksandr-kotlyar.github.io/coverage-history/checkout/feature-express/50646196624/diff/50644592221/demo/rates.py.gcov.html#L19)

![S3 dashboard showing coverage for feature/express, main and fix/tax](docs/coverage-dashboard.png)

In this example, `feature/express` went from 76% to 84%. That's **8 percentage points**
above its previous run and **4 points** above `main`. Click **feature/express** for
the branch history, **#105** for the CI run, or **84.00%** for its HTML report.
Select **Branch** or **Run Date** to sort, then select it again to reverse the order.
On S3, **Latest report** opens the newest run’s HTML when available.
[Try it locally](#try-it-locally).

## Hosting and integrations

| Where to publish | Integration | Where to find it |
| --- | --- | --- |
| [GitLab Pages](#gitlab-pages) | [GitLab CI/CD component](templates/pages.yml) | [GitLab CI/CD Catalog](https://gitlab.com/explore/catalog/aleksandr-kotlyar/coverage-history) |
| [S3 or MinIO](#s3-with-gitlab-cicd) | [GitLab CI/CD template](ci/s3-publish.gitlab-ci.yml) | Available. Tested with GitLab CI and MinIO. |
| [S3 or MinIO](#s3) | [GitLab CI/CD component](templates/s3.yml) | [GitLab CI/CD Catalog](https://gitlab.com/explore/catalog/aleksandr-kotlyar/coverage-history) |
| [S3 or MinIO](#s3-with-github-actions) | [GitHub Action](action.yml) | [GitHub Marketplace](https://github.com/marketplace/actions/coverage-history-for-s3) |
| [GitHub Pages](#github-pages) | [GitHub Action](action.yml) | [GitHub Marketplace](https://github.com/marketplace/actions/coverage-history-for-s3) |

## Connect your coverage job

Set `report-file` under `with` in GitHub Actions or `inputs` in GitLab.
Use a path that exists **in the publishing job**. If tests run in another job,
transfer the file and any HTML assets as artifacts. The publisher detects the
format from the contents and reads the branch, default branch, commit and run ID from CI.

| Report | Example `report-file` |
| --- | --- |
| LCOV | `build/coverage.info` or `build/lcov.info` |
| Cobertura XML | `build/coverage.xml` |
| JaCoCo XML | `build/jacoco.xml` |
| coverage.py JSON | `build/coverage.json` |
| gcovr JSON, full or summary | `build/gcovr.json` or `build/gcovr-summary.json` |
| Istanbul JSON, full or summary | `build/coverage-final.json` or `build/coverage-summary.json` |
| `llvm-cov export` JSON | `build/llvm.json` |
| ReportGenerator XML or JSON | `build/Summary.xml` or `build/Summary.json` |
| Legacy text summary (`lines 75%`) | `build/lines.txt` |

All [sample reports](tests/reports) give you percentages and numeric deltas.
For a full HTML report and [line-by-line comparisons](#optional-comparisons)
from one file, use LCOV with Git and `genhtml` in the publishing job.

```yaml
report-file: build/coverage.info
```

For XML, JSON or text, add `html-dir` to make **Coverage** clickable.
Supply the directory containing `index.html`. This also overrides the generated
full report for LCOV.

```yaml
report-file: build/jacoco.xml
html-dir: build/html
```

| Action or component input | CLI or standalone GitLab template | Default |
| --- | --- | --- |
| `report-file` | `COVERAGE_REPORT_FILE` | Required for percentages |
| `html-dir` | `COVERAGE_HTML_DIR` | Generate HTML for LCOV when possible |
| `app` | `COVERAGE_APP` | Repository name, used in the Pages URL |
| `name` | `COVERAGE_NAME` | Same as `app` |

For multiple apps on Pages, use `targets` (`COVERAGE_TARGETS`) instead of the
inputs above. Give each app a unique directory.

```json
[
  { "app": "backend", "report_file": "backend/coverage.xml", "html_dir": "backend/htmlcov" },
  { "app": "frontend", "report_file": "frontend/lcov.info" }
]
```

S3 accepts one report per job. Use a separate `service` for each history.
The default service is `unit`.

### Optional comparisons

**Diff** links to the comparison with the previous pipeline on the branch.
**Vs master** compares against the latest published pipeline on the default
branch. The column uses your default branch name.
Without matching HTML the delta stays visible as text.

For LCOV, put Git and `genhtml` (tested with LCOV 2.6) on the publisher's
`PATH`. Check out the measured commit with its history. Use tracked source
paths relative to the repository root in the LCOV file.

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
It takes precedence over both generators.

## GitHub Actions

Use `destination: pages` for GitHub Pages or `destination: s3` for S3 and MinIO.
The default is `s3`.

Use a Linux runner with Python 3. For [LCOV reports and comparisons](#optional-comparisons),
install `genhtml` in the publishing job and check out the measured commit with
full history. On pull requests the actions use the source branch and head SHA.
On pushes they use the ref name and push SHA. Reruns keep the same workflow run ID.

### GitHub Pages

Choose **GitHub Actions** as the [Pages publishing source](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).
Add this job under `jobs` after a job that uploads the contents of `build/` as the `unit` artifact.
See the [live workflow](https://github.com/aleksandr-kotlyar/coverage-history/blob/demo/pages/.github/workflows/pages-demo.yml)
for an example that installs LCOV and passes a single report file.
The action uploads a `github-pages` artifact by default. Only `deploy: 'true'` also
deploys it. For an artifact-only preview, omit the deployment permissions and environment.

```yaml
publish-pages:
  needs: unit
  runs-on: ubuntu-latest
  if: github.event_name == 'push' && github.ref_type == 'branch' && github.ref_name == github.event.repository.default_branch
  concurrency: coverage-pages
  permissions:
    contents: read
    pages: write
    id-token: write
  environment:
    name: github-pages
    url: ${{ steps.coverage.outputs.page-url }}
  steps:
    - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6
      with:
        fetch-depth: 0
        persist-credentials: false
    - uses: actions/download-artifact@37930b1c2abaa49bbe596cd826c3c89aef350131 # v7
      with:
        name: unit
        path: build
    - id: coverage
      uses: aleksandr-kotlyar/coverage-history@v0.3.0
      with:
        destination: pages
        report-file: build/coverage.info
        deploy: 'true'
```

The action caches `.pages-cache/` between runs. Use a distinct `cache-key` for each
dashboard. [GitHub cache scope](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache)
keeps PR updates out of the default branch's cache. Use S3 for shared history across
trusted branches or if cache eviction would lose important reports.

### S3 with GitHub Actions

Run this step after checkout in a **trusted** job with `s5cmd` on `PATH` and the report in the
workspace. Set job-level `concurrency: coverage-s3-unit` for all writers to this
service. Store each credential as a [separate secret](https://docs.github.com/en/actions/reference/security/secure-use).
Use a hostname without the scheme for `S3_HOST`. Never pass storage credentials to
untrusted pull requests.

```yaml
- uses: aleksandr-kotlyar/coverage-history@v0.3.0
  with:
    destination: s3
    report-file: build/coverage.info
    bucket: ${{ secrets.COVERAGE_BUCKET }}
    s3cfg: |
      host_base = ${{ secrets.S3_HOST }}
      access_key = ${{ secrets.S3_ACCESS_KEY }}
      secret_key = ${{ secrets.S3_SECRET_KEY }}
```

The dashboard defaults to `coverage/<owner>/<repository>/unit/index.html`. Override
`prefix` or `project` to choose another path. Both S3 integrations use the same
[publisher](scripts/publish_s3.sh) and s3cfg format.

## GitLab Pages

### pages

On [GitLab 18.7+](https://docs.gitlab.com/ci/components/#use-component-context-in-components),
save the report and optional HTML as artifacts of the `unit` job. The component
creates the `publish-pages` job and fetches the indexer at the selected commit.

```yaml
stages: [test, coverage-history]

include:
  - component: $CI_SERVER_FQDN/aleksandr-kotlyar/coverage-history/pages@v0.3.0
    inputs:
      stage: coverage-history
      indexer-project: "90411707"
      coverage-job: unit
      report-file: build/coverage.info
```

If your pipeline already has a `deploy` stage, omit the `stages` and `stage` lines.
The job publishes from the default branch. Override `rules` to include other
trusted branches. For LCOV reports and comparisons, use an `image` with Python 3, curl, Git and
`genhtml`, or install LCOV as in the [live pipeline](https://gitlab.com/aleksandr-kotlyar/coverage-history/-/blob/demo/pages/.gitlab-ci.yml).

Use the same `cache-key` for runs you want to compare. [GitLab cache separation](https://docs.gitlab.com/ci/caching/#cache-key-names)
can give protected and unprotected branches different histories even with the same key.
Clearing the cache loses history. Use S3 for persistent storage.

## S3 component for GitLab

### s3

On [GitLab 18.7+](https://docs.gitlab.com/ci/components/#use-component-context-in-components),
include the component from the [GitLab.com mirror](https://gitlab.com/aleksandr-kotlyar/coverage-history).
On a self-managed instance, mirror the project locally and substitute its path and numeric ID.
Set up the [bucket, s3cfg file, image and job token](#s3-with-gitlab-cicd).
Use the mirror’s numeric project ID for `indexer-project`. The component downloads
its Python modules and publisher at the exact SHA selected by the include.

```yaml
stages: [test, coverage-history]

include:
  - component: $CI_SERVER_FQDN/aleksandr-kotlyar/coverage-history/s3@v0.3.0
    inputs:
      stage: coverage-history
      indexer-project: "90411707"
      image: $COVERAGE_PUBLISH_IMAGE
      coverage-job: unit
      report-file: build/coverage.info
```

This creates `publish-s3-unit` on the default branch. The stage defaults to `deploy`.
Each `service` gets its own job and history. Publication errors fail the pipeline.
For LCOV reports and comparisons, include Git and `genhtml` in the job image.

## S3 with GitLab CI/CD

Use the [GitLab template](ci/s3-publish.gitlab-ci.yml) for a dashboard per service.
The [publisher](scripts/publish_s3.sh) downloads earlier run metadata, generates the
dashboard and uploads reports before updating links. It never deletes objects.

1. Use the GitLab.com mirror or your own copy. Allow the consumer's [CI job token](https://docs.gitlab.com/ci/jobs/ci_job_token/)
   to read the files.
2. Set `COVERAGE_BUCKET` as a masked CI/CD variable. Set `COVERAGE_S3CFG` as a **File**
   variable containing `access_key`, `secret_key` and `host_base` in s3cfg format.
   The publisher needs to list and read run metadata and write objects under the service prefix.
3. Set `COVERAGE_PUBLISH_IMAGE` to an image with `sh`, `python3`, `s5cmd` and `curl`.
   Include Git and `genhtml` for LCOV reports and comparisons.

```yaml
include:
  - project: aleksandr-kotlyar/coverage-history
    file: /ci/s3-publish.gitlab-ci.yml
    ref: "v0.3.0"

coverage_s3:
  extends: .coverage_publish_s3
  stage: deploy
  image: $COVERAGE_PUBLISH_IMAGE
  needs: [{ job: unit, artifacts: true }]
  variables:
    GIT_STRATEGY: fetch
    GIT_DEPTH: "0"
    COVERAGE_INDEXER_PROJECT: "90411707"
    COVERAGE_INDEXER_REF: "v0.3.0"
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

Serve `coverage/<CI_PROJECT_NAME>/unit/index.html` through your storage's HTTP endpoint
or a static web server. The publisher leaves bucket access settings unchanged.

<details>
<summary>Storage paths, retries and retention</summary>

The root is `<COVERAGE_S3_PREFIX>/<COVERAGE_PROJECT>/<COVERAGE_SERVICE>/`.
The prefix defaults to `coverage`, the project to `CI_PROJECT_NAME`. Set a unique
`COVERAGE_PROJECT` when projects with the same name share a bucket.

```text
index.html                                      service dashboard
branches/<branch-key>/index.html                branch history
branches/<branch-key>/latest/index.html         redirect to the latest report
branches/<branch-key>/runs/<run-key>/index.html run summary
branches/<branch-key>/runs/<run-key>/coverage-summary.json
branches/<branch-key>/runs/<run-key>/html/      full HTML report
manifests/index.json                            service metadata
manifests/branches/<branch-key>.json            branch metadata
manifests/runs/<run-key>.json                   source of history
inputs/<run-key>                                raw report for comparisons
```

- A branch key combines a slug with eight hex digits of the original name's SHA-1.
  This distinguishes `feature/foo` from `feature-foo`.
- The S3 dashboard and branch history use the publishing job's `CI_PIPELINE_URL`
  to link pipeline IDs to GitLab pipelines or GitHub Actions runs in the same project.
  This exposes the project URL to dashboard readers. Unset the variable to show plain
  IDs instead. Manifests keep relative paths and IDs only.
- A run key is `<CI_PIPELINE_ID>-<CI_COMMIT_SHORT_SHA>`. A retry replaces the same run.
  A late run leaves `latest/` alone if the downloaded metadata includes a newer pipeline.
- Keep run metadata and reports together when setting retention rules. Each publication
  rebuilds the service index and the current branch's history. Expiring only the HTML
  leaves broken links. Expiring only the metadata hides reports from rebuilt indexes.
- The script stops on listing errors unless `s5cmd` reports `no object found`. It uses
  HTTPS by default. The s3cfg accepts `use_https` and `bucket_location`.
  `COVERAGE_S3_REGION` overrides the signing region.
- The Python generator works locally. It reads `COVERAGE_STATE_DIR/manifests/runs/`,
  writes `publish.paths` in the same state directory and builds files in
  `COVERAGE_PUBLIC_DIR`. The defaults are `.coverage-state` and `public`.
  The publisher creates a fresh state directory for each job.

</details>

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
    Render -->|pages| Public["public/"] --> Pages["GitHub Pages or GitLab Pages"]
    Render -->|s3| Plan["Local files and upload plan"] --> Publish["publish_s3.sh"] --> Bucket["S3 bucket"]
```

[inputs.py](inputs.py) reads the CI environment and report paths. The indexer selects
[pages.py](pages.py) or [s3.py](s3.py) from `COVERAGE_LAYOUT`. Both use [line_coverage.py](line_coverage.py)
for report totals, [history.py](history.py) for numeric deltas, [diff_reports.py](diff_reports.py)
for HTML reports and comparisons, and [render.py](render.py) for the dashboard.

For a custom CI job, pass `CI_COMMIT_REF_NAME`, `CI_COMMIT_SHA`, `CI_PIPELINE_ID` and
`CI_PROJECT_URL` for Pages links. `COVERAGE_BRANCH` overrides the ref name.
`CI_COMMIT_SHORT_SHA` defaults to the first eight characters of the SHA,
`CI_PIPELINE_CREATED_AT` to the current UTC time and `CI_DEFAULT_BRANCH` to `master`.
S3 requires a numeric pipeline ID and a short or full commit SHA.

## Try it locally

From the repository root, run this Bash example with Python 3. It builds the S3 dashboard
above in a temporary directory. No bucket, credentials or CI runner required.

```bash
(
  set -eu
  indexer="$PWD/indexer.py"
  cd "$(mktemp -d)"
  export COVERAGE_LAYOUT=s3 COVERAGE_PROJECT=shop COVERAGE_SERVICE=unit
  export COVERAGE_PUBLIC_DIR=public COVERAGE_STATE_DIR=.coverage-state COVERAGE_S3_PREFIX=coverage
  export COVERAGE_NAME=Checkout COVERAGE_REPORT_FILE=build/coverage.xml COVERAGE_HTML_DIR=build/coverage_html_unit
  export CI_DEFAULT_BRANCH=main
  mkdir -p build/coverage_html_unit .coverage-state/manifests

  run() {
    echo "<h1>$2 · $3% line coverage</h1>" > build/coverage_html_unit/index.html
    echo "<coverage lines-valid='100' lines-covered='$3'/>" > build/coverage.xml
    CI_PIPELINE_ID="$1" COVERAGE_BRANCH="$2" CI_COMMIT_SHORT_SHA="$4" \
      python3 "$indexer"
    # Simulate the metadata download before the next CI job.
    cp -R public/manifests/runs .coverage-state/manifests/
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
pipeline finishes later. The local demo has no CI links, so pipeline IDs appear as text.

## Docker and tests

The [Docker image](Dockerfile) includes both layouts. It omits Git and `genhtml`. Build it from the repository root
or use the [GitLab image build job](.gitlab-ci-cov.yaml).
Run it from the directory containing the artifacts and pass the CI variables above as
needed. The default Pages layout writes `public/` and `.pages-cache/` in that directory.

```bash
docker build -t coverage-history .
docker run --rm -v "$PWD:/work" \
  -e COVERAGE_APP=shop -e COVERAGE_REPORT_FILE=build/coverage.info -e COVERAGE_HTML_DIR=build/html \
  -e CI_COMMIT_REF_NAME -e CI_COMMIT_SHA -e CI_PIPELINE_ID -e CI_PROJECT_URL \
  -e CI_DEFAULT_BRANCH -e CI_PIPELINE_CREATED_AT coverage-history
```

Run the [test suite](tests/) with Python 3 and Git. The [integration tests](tests/check_publish_with_s5cmd.py) use
a real `s5cmd` on `PATH` and a local test server. Neither suite needs a bucket.

```bash
python3 -m unittest discover -s tests
python3 tests/check_publish_with_s5cmd.py
```

## Consulting

If your team wants to adapt this project for enterprise-grade shared storage and concurrency guarantees, I can support design and implementation as a dedicated consulting engagement.
