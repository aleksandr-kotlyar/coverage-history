# Changelog

## Unreleased

- Pages now uses the same HTML indexes, branch keys and report layout as S3.
  Keep the existing cache key to import prior history and preserve report URLs.
  Update bookmarks to branch histories from the dashboard. See the
  [Pages cache](docs/reference.md#pages-cache) for recovery instructions.
- GitLab S3 paths now include the full project namespace. Set
  `COVERAGE_PROJECT: "$CI_PROJECT_NAME"` before upgrading to keep using
  an existing name-only history.
- After each release, GHCR and GitLab remove older intermediate images.
  Pin a release SHA to keep pulling the same build.
- The GitHub Action and the `actions/pages` and `actions/s3` entry points
  run the publisher from GHCR. Use a Linux runner with Docker and remove
  manual LCOV and `s5cmd` setup. Set `image` for mirrors or extra tools.
- GitLab Pages and S3 components now use a shared image with the publisher,
  Git, LCOV and `s5cmd`. Remove `indexer-project` and any LCOV setup.
  Omit `image` or point it to a mirror or derivative of the bundled image.
- S3 publishing skips two uploads per run. Read run metadata from the branch
  index and open the HTML report directly at `<run-key>/html/index.html`.
  Existing run pages and summaries stay in storage. Istanbul
  `coverage-summary.json` is still supported as input.

## v0.4.0

- Choose Light or Dark on the dashboard. The default follows your system theme.
- Apply the same choice to supported HTML reports and diffs on Pages and S3.
  See [supported generators](docs/reference.md#light-and-dark-themes).

## v0.3.0

- Generate the full HTML report from LCOV with Git and `genhtml` when `html-dir` is omitted.
- Use one GitHub Action for GitHub Pages (`destination: pages`) and S3 or MinIO
  (`destination: s3`, the default). The existing `actions/pages` and `actions/s3` paths still work.
- Publish reports to GitLab Pages with the `pages` component.
  It fetches the indexer at the selected revision and keeps history in the GitLab cache.
- Rename the GitLab component `coverage-s3` to `s3` and its job to `publish-s3-<service>`.

## v0.2.0

- Read line coverage directly from LCOV, XML and JSON reports with `report-file`.
- Link each percentage to the run's HTML report when `html-dir` is set.
- Generate LCOV comparisons with `genhtml` for the previous pipeline and the default branch.
  Custom scripts and prebuilt HTML comparisons are also supported.
- Publish one report per S3 service or multiple apps on a single Pages site.

## v0.1.1

Only `coverage-s3` appears in the GitLab CI/CD Catalog for this version.
If you include the standalone template directly, change its path from
`/templates/s3-publish.gitlab-ci.yml` to `/ci/s3-publish.gitlab-ci.yml` when upgrading.

## v0.1.0

Publish HTML line coverage reports to S3 or MinIO from GitHub Actions or GitLab CI/CD.
Each branch has a history and a stable link to its latest report. The dashboard compares
each run with its predecessor and each branch with the default branch.

- GitHub Actions users can use the repository root or the existing `actions/s3` path.
- GitLab users can include the `coverage-s3` component on GitLab 18.7 or later.
- Optional `diff-cover` reports highlight changed lines. Without the tool, coverage
  differences remain visible as plain numbers.
- GitHub Pages remains in preview. The GitLab Pages job is documented in the README.
