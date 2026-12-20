#!/bin/sh
set -eu

python3 -m pip install -q coverage==7.13.4 -r requirements-diff-cover.txt
python3 -m coverage run --include=demo/checkout.py,demo/rates.py -m unittest discover -s demo
python3 -m coverage html -d build/coverage_html_unit --title="Checkout"
python3 -m coverage xml -o build/coverage.xml
total=$(python3 -m coverage report --format=total --precision=2)
echo "lines $total%" | tee build/coverage-summary_unit.txt
