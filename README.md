# Coverage History

[![Latest release](https://img.shields.io/github/v/release/aleksandr-kotlyar/coverage-history?label=Release&color=2ea44f)](https://github.com/aleksandr-kotlyar/coverage-history/releases/latest)
[![GitHub Marketplace](https://img.shields.io/badge/GitHub-Marketplace-24292f?logo=github&logoColor=white)](https://github.com/marketplace/actions/coverage-history)
[![GitLab CI/CD Catalog](https://img.shields.io/badge/GitLab-CI%2FCD%20Catalog-fc6d26?logo=gitlab&logoColor=white)](https://gitlab.com/explore/catalog/aleksandr-kotlyar/coverage-history)

See how line coverage changed since the last run on your branch and
how it compares with the default branch. Keep your test tools and publish
their reports to GitHub Pages, GitLab Pages, S3 or MinIO.

[GitHub Pages demo][gh-demo] · [GitLab Pages demo][gl-demo] ·
[Line-by-line diff][diff-demo] · [Try it locally][local]

![Checkout coverage by branch, with changes since the last run and vs main](docs/coverage-dashboard.png)

Here, `feature/express` gained 8 percentage points since its last run
and leads `main` by 4. Select a branch for its history, a pipeline for the
CI run or a percentage for the full report when available.

| Publish from | Pages | S3 or MinIO |
| --- | --- | --- |
| GitHub Actions | [GitHub Pages](#github-pages) | [S3 job](#s3-and-minio) |
| GitLab CI/CD | [GitLab Pages](#pages) | [S3 component](#s3) |

Pages keeps history in the CI cache. Use S3 or MinIO to share history
across trusted branches or keep it when caches expire.

## Choose a report

Pass the path **as it appears in the publishing job**. Use `with` in
GitHub Actions or `inputs` in GitLab. The publisher detects the format from
the contents. CI supplies the project, branch, default branch, commit and
run ID.

**LCOV with source views and comparisons** requires Git, `genhtml` and the
measured checkout. Use tracked source paths relative to the repository
root. One file gives you a full report on the first run.

```yaml
report-file: build/coverage.info
```

**Any supported format with your own HTML** works with these two inputs.
The directory must contain `index.html` and its assets. Your HTML takes
precedence over the generated LCOV report.

```yaml
report-file: build/jacoco.xml
html-dir: build/html
```

Every format below provides percentages and numeric changes. Use the same
`report-file` input in all four examples. See the [test files](tests/reports).

| Format | Example `report-file` |
| --- | --- |
| LCOV | `build/coverage.info` or `build/lcov.info` |
| Cobertura XML | `build/coverage.xml` |
| JaCoCo XML | `build/jacoco.xml` |
| coverage.py JSON | `build/coverage.json` |
| gcovr JSON | `build/gcovr.json` or `build/gcovr-summary.json` |
| Istanbul JSON | `build/coverage-final.json` or `build/coverage-summary.json` |
| LLVM JSON (`llvm-cov export`) | `build/llvm.json` |
| ReportGenerator | `build/Summary.xml` or `build/Summary.json` |
| Text (`lines 75%`) | `build/lines.txt` |

**Diff** compares with the previous run on the same branch. **Vs main**
compares with the latest published run on `main` (or your default branch).
With LCOV, Git history and `genhtml`, both columns link to line-by-line
comparisons when the baseline is available. Otherwise, changes appear
as plain numbers.

[Input and environment variable names][inputs] · [Multiple apps][apps] ·
[Custom comparisons][diffs]

### Before publishing

Start with a test job called `unit` that saves the report and any HTML
assets. Pick **one** publishing job below. Each example publishes from the
default branch. For branch comparisons, also publish the trusted branches
you want to track. Keep secrets away from untrusted code and restrict
access to reports that contain source code.

The examples use `master`. For reproducible builds, pin the full SHA of a
released commit with a [published image][docker]. A later release can
remove intermediate SHA images.

## GitHub Action

Upload the contents of `build/` as an artifact named `unit` in the test job.
Add the publishing job under `jobs` in the same workflow. Both examples use
the [same Action](action.yml). The default destination is `s3`.

Use a Linux runner with Docker, such as `ubuntu-latest`. The Action runs
the publisher from [GHCR][gh-image] with Python, Git, LCOV and `s5cmd`
included. Keep report files and custom scripts in the workspace.
When upgrading from [v0.4.0][gh-release], remove the LCOV and `s5cmd`
installation steps once you switch to the containerized Action.

Set [concurrency][gh-queue] on the publishing job in every workflow that
writes to the same destination. Use one group across all branches.
`queue: max` lets up to 100 jobs wait. The default queue replaces a
waiting job when another arrives, which can leave gaps in history.

### GitHub Pages

Select **GitHub Actions** as the [Pages source][pages-source]. To build
the `github-pages` artifact without deploying, omit `deploy`, `environment`
and the `pages` and `id-token` permissions.

```yaml
publish-pages:
  needs: unit
  runs-on: ubuntu-latest
  if: >-
    github.event_name == 'push' &&
    github.ref_type == 'branch' &&
    github.ref_name == github.event.repository.default_branch
  concurrency:
    group: coverage-pages
    queue: max
  permissions:
    contents: read
    pages: write
    id-token: write
  environment:
    name: github-pages
    url: ${{ steps.coverage.outputs.page-url }}
  steps:
    - uses: actions/checkout@v7
      with:
        fetch-depth: 0
        persist-credentials: false
    - uses: actions/download-artifact@v8
      with:
        name: unit
        path: build
    - id: coverage
      uses: aleksandr-kotlyar/coverage-history@master
      with:
        destination: pages
        report-file: build/coverage.info
        deploy: 'true'
```

Open the URL in the `github-pages` environment.
[GitHub cache scope][gh-cache] keeps pull request caches separate from
the default branch. [Demo workflow][gh-workflow]

### S3 and MinIO

Create four [GitHub secrets][gh-secrets] matching the names below.
Use a hostname without a scheme for `S3_HOST`. The storage account needs
to list and read prior runs and write reports under the service prefix.
If your provider requires the bucket name in the hostname, see
[virtual-hosted addressing](docs/reference.md#virtual-hosted-addressing).

```yaml
publish-s3:
  needs: unit
  runs-on: ubuntu-latest
  if: >-
    github.event_name == 'push' &&
    github.ref_type == 'branch' &&
    github.ref_name == github.event.repository.default_branch
  concurrency:
    group: coverage-s3-unit
    queue: max
  permissions:
    contents: read
  steps:
    - uses: actions/checkout@v7
      with:
        fetch-depth: 0
        persist-credentials: false
    - uses: actions/download-artifact@v8
      with:
        name: unit
        path: build
    - uses: aleksandr-kotlyar/coverage-history@master
      with:
        destination: s3
        report-file: build/coverage.info
        bucket: ${{ secrets.COVERAGE_BUCKET }}
        s3cfg: |
          host_base = ${{ secrets.S3_HOST }}
          access_key = ${{ secrets.S3_ACCESS_KEY }}
          secret_key = ${{ secrets.S3_SECRET_KEY }}
```

Serve `coverage/<owner>/<repository>/unit/index.html` from the bucket.
Use a separate group for each [independent service][writers].

## Components

On [GitLab 18.7+][gl-context], save `build/` in `unit.artifacts.paths`.
Add the component to `.gitlab-ci.yml`. If you already define stages, append
`coverage-history` to your list or select an existing stage. Both components
default to `deploy`.

Both components use the same [GitLab image][gl-image] tagged with the
component commit SHA. It includes the publisher, Git, LCOV and `s5cmd`.
When upgrading from v0.4.0, remove `indexer-project`, any LCOV installation
step and the old `image` override. For self-managed GitLab, mirror the
[repository][gl-project] and adjust the component path. Use the optional
`image` input if your runners need a [local image mirror][docker].

### pages

The [pages component](templates/pages.yml) creates `publish-pages`.
It publishes the site to GitLab Pages and caches the history.

```yaml
stages: [test, coverage-history]

include:
  - component: $CI_SERVER_FQDN/aleksandr-kotlyar/coverage-history/pages@master
    inputs:
      stage: coverage-history
      coverage-job: unit
      report-file: build/coverage.info
```

Find the site under **Deploy > Pages**. [Cache separation][gl-cache]
can give protected and unprotected branches different histories even with
the same cache key. [Demo pipeline][gl-workflow]

### s3

The [s3 component](templates/s3.yml) creates `publish-s3-unit`.
Set these GitLab CI/CD variables. Use the **File** type for `COVERAGE_S3CFG`.

| Variable | Value |
| --- | --- |
| `COVERAGE_BUCKET` | Destination bucket |
| `COVERAGE_S3CFG` | File with `host_base`, `access_key` and `secret_key` |

Use a hostname without a scheme and credentials that can list, read and
write under the service prefix. Disable CI debug tracing for this job.

```yaml
stages: [test, coverage-history]

include:
  - component: $CI_SERVER_FQDN/aleksandr-kotlyar/coverage-history/s3@master
    inputs:
      stage: coverage-history
      coverage-job: unit
      report-file: build/coverage.info
```

Serve `coverage/<CI_PROJECT_PATH>/unit/index.html` from the bucket.
The path includes all parent groups. To keep an existing name-only
history, set `COVERAGE_PROJECT: "$CI_PROJECT_NAME"` in your CI variables
before upgrading. The job [serializes writes][writers] per service within the project.

[Virtual-hosted addressing](docs/reference.md#virtual-hosted-addressing) ·
[Storage and retention][storage] · [Standalone GitLab template][template]

## Contribute

[Run the tests][tests] or [try the local demo][local] before opening a
pull request. For a parsing issue, [open an issue][issues] with the tool
version, a sanitized sample and the line coverage you expected.

[Architecture and Docker][architecture] · [Changelog](CHANGELOG.md) ·
[MIT license](LICENSE)

## Consulting

For help adapting shared storage or coordinating concurrent publishers,
contact [Aleksandr Kotlyar](https://github.com/aleksandr-kotlyar).

[gh-demo]: https://aleksandr-kotlyar.github.io/coverage-history/checkout/
[gl-demo]: https://coverage-history-447715.gitlab.io/checkout/
[diff-demo]: https://aleksandr-kotlyar.github.io/coverage-history/checkout/feature-express/50646196624/diff/50644592221/demo/rates.py.gcov.html#L19
[local]: docs/reference.md#try-it-locally
[inputs]: docs/reference.md#report-inputs
[apps]: docs/reference.md#multiple-apps
[diffs]: docs/reference.md#comparisons
[gh-image]: https://github.com/aleksandr-kotlyar/coverage-history/pkgs/container/coverage-history
[gh-release]: https://github.com/aleksandr-kotlyar/coverage-history/releases/tag/v0.4.0
[pages-source]: https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages
[gh-cache]: https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache
[gh-queue]: https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency
[writers]: docs/reference.md#concurrent-publishers
[gh-workflow]: https://github.com/aleksandr-kotlyar/coverage-history/blob/demo/pages/.github/workflows/pages-demo.yml
[gh-secrets]: https://docs.github.com/en/actions/reference/security/secure-use
[gl-context]: https://docs.gitlab.com/ci/components/#use-component-context-in-components
[gl-project]: https://gitlab.com/aleksandr-kotlyar/coverage-history
[gl-image]: https://gitlab.com/aleksandr-kotlyar/coverage-history/container_registry
[gl-cache]: https://docs.gitlab.com/ci/caching/#cache-key-names
[gl-workflow]: https://gitlab.com/aleksandr-kotlyar/coverage-history/-/blob/demo/pages/.gitlab-ci.yml
[storage]: docs/reference.md#storage-and-retention
[template]: docs/reference.md#standalone-gitlab-template
[tests]: docs/reference.md#docker-and-tests
[issues]: https://github.com/aleksandr-kotlyar/coverage-history/issues
[architecture]: docs/reference.md#how-it-works
[docker]: docs/reference.md#docker-and-tests
