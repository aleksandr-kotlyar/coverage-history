#!/bin/sh
set -eu

# Pin the same genhtml on both runners. The distro version can misclassify deleted lines.
tools=$(mktemp -d)
curl -fsSL --retry 3 https://github.com/linux-test-project/lcov/releases/download/v2.6/lcov-2.6.tar.gz -o "$tools/lcov.tar.gz"
echo "67a45db99b8ef0260c3fac9a2e3749fd8fa350a15e235dd3c29b356d97755c75  $tools/lcov.tar.gz" | sha256sum -c -
tar -xzf "$tools/lcov.tar.gz" -C "$tools"
export PATH="$tools/lcov-2.6/bin:$PATH"
genhtml --version

python3 -m pip install -q coverage==7.13.4
python3 -m coverage run --include=demo/checkout.py,demo/rates.py -m unittest discover -s demo
mkdir -p build
python3 -m coverage lcov -o build/current.info
total=$(python3 -m coverage report --format=total --precision=2)
echo "lines $total%" | tee build/coverage-summary_unit.txt
genhtml build/current.info --title Checkout -o build/coverage_html_unit
