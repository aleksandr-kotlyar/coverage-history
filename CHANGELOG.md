# Changelog

## v0.1.0

Publish HTML line coverage reports to S3 or MinIO from GitHub Actions or GitLab CI/CD.
Each branch has a history and a stable link to its latest report. The dashboard compares
each run with its predecessor and each branch with the default branch.

- GitHub Actions users can use the repository root or the existing `actions/s3` path.
- GitLab users can include the `coverage-s3` component on GitLab 18.7 or later.
- Optional `diff-cover` reports highlight changed lines. Without the tool, coverage
  differences remain visible as plain numbers.
- GitHub Pages remains in preview. The GitLab Pages job is documented in the README.
