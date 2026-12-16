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

Expected artifact layout per target:

- HTML report: `build/coverage_html_<job_name>/index.html`
- Summary file: `build/coverage-summary_<job_name>.txt` (for `lines XX%`)

## Local Run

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

## Keeping history across runs

Save and restore both `.pages-cache/manifests/` and `.pages-cache/reports/` between runs.
The indexer removes entries from the manifest when it cannot find the corresponding report's `index.html`.

If concurrent pipelines share a cache, one pipeline can overwrite another's updates.
Serialize updates to the shared history to avoid losing runs.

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

## Consulting

If your team wants to adapt this project for enterprise-grade shared storage and concurrency guarantees, I can support design and implementation as a dedicated consulting engagement.
