#!/usr/bin/env python3
"""Select the coverage layout for a CI job."""

import os

import inputs

GOLDEN_WARNING = "\033[38;5;179m"
RESET_COLOR = "\033[0m"

PAGES_LAYOUT = "pages"
S3_LAYOUT = "s3"


def print_target_warnings(target_warnings):
    if target_warnings:
        print(f"{GOLDEN_WARNING}WARNING: some COVERAGE_TARGETS were skipped:{RESET_COLOR}")
        for msg in target_warnings:
            print(f"{GOLDEN_WARNING}- {msg}{RESET_COLOR}")


def main():
    coverage_targets, target_warnings = inputs.load_coverage_targets_from_env()
    if not coverage_targets:
        print_target_warnings(target_warnings)
        inputs.fail("no valid coverage targets found. Job failed.")

    # The S3 template downloads only the modules needed for that layout.
    layout = os.environ.get("COVERAGE_LAYOUT", PAGES_LAYOUT)
    if layout == S3_LAYOUT:
        import s3 as publisher
    elif layout == PAGES_LAYOUT:
        import pages as publisher
    else:
        inputs.fail(f"unknown COVERAGE_LAYOUT '{layout}', expected '{PAGES_LAYOUT}' or '{S3_LAYOUT}'")

    publisher.run(coverage_targets, inputs.read_ci_context())
    print_target_warnings(target_warnings)


if __name__ == "__main__":
    main()
